"""Stockout risk math for the products on an inbound shipment (no database, no LLM)."""

from datetime import date, timedelta

import pytest

from app.impact.engine import ImpactConfig, ProductInput, assess_product, assess_products, available_date, worst_risk
from app.models import RiskLevel

TODAY = date(2026, 12, 1)
DEFAULT = ImpactConfig()


# A day this many days after TODAY.
def day(n: int) -> date:
    return TODAY + timedelta(days=n)


# A product with the given stock, daily sales and optional promo.
def product(stock=100, rate=10.0, promo=None, product_id=1) -> ProductInput:
    return ProductInput(product_id=product_id, stock_on_hand=stock, daily_sales_rate=rate, next_promo_date=promo)


# The ETA whose available date (ETA + 3 customs + 1 delivery) lands on day n.
def eta_available_on(n: int) -> date:
    return day(n - 4)


# ---------- Available date ----------


# Available = ETA + customs buffer + delivery buffer, 3 and 1 days by default.
def test_available_date_adds_default_buffers():
    assert available_date(date(2026, 12, 10), DEFAULT) == date(2026, 12, 14)


# The buffers come from config.
def test_available_date_uses_configured_buffers():
    config = ImpactConfig(customs_buffer_days=5, delivery_buffer_days=2)
    assert available_date(date(2026, 12, 10), config) == date(2026, 12, 17)


# No ETA means no available date.
def test_available_date_is_none_without_eta():
    assert available_date(None, DEFAULT) is None


# ---------- Risk levels ----------


# The worked example from the plan: the promo speeds up the stockout and runs through the gap.
def test_high_when_stockout_before_available_and_promo_in_gap():
    impact = assess_product(product(stock=100, rate=10, promo=day(4)), date(2026, 12, 10), TODAY, DEFAULT)
    assert impact.available_date == date(2026, 12, 14)
    assert impact.stockout_date == date(2026, 12, 7)  # 40 sold before the promo, then 60 at 30/day
    assert impact.gap_days == 7
    assert impact.units_short == 210  # 10*4 + 30*9 demanded before arrival, minus 100 on hand
    assert impact.promo_date == day(4)
    assert impact.risk_level == RiskLevel.high


# A promo that starts inside the gap (after the stockout) is also high.
def test_high_when_promo_starts_after_stockout_but_before_available():
    impact = assess_product(product(stock=30, rate=10, promo=day(5)), eta_available_on(8), TODAY, DEFAULT)
    assert impact.stockout_date == day(3)
    assert impact.risk_level == RiskLevel.high
    assert impact.units_short == 10 * 5 + 30 * 3 - 30


# Stockout before available with no promo is medium.
def test_medium_when_stockout_before_available_without_promo():
    impact = assess_product(product(stock=50, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert impact.stockout_date == day(5)
    assert impact.gap_days == 3
    assert impact.units_short == 30
    assert impact.promo_date is None
    assert impact.risk_level == RiskLevel.medium


# Stock lasts past the available date by fewer than 3 days: low.
def test_low_when_fewer_than_three_days_spare():
    impact = assess_product(product(stock=100, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert impact.stockout_date == day(10)
    assert impact.gap_days == 0
    assert impact.units_short == 0
    assert impact.risk_level == RiskLevel.low


# Plenty of cover: none.
def test_none_when_stock_covers_well_past_available():
    impact = assess_product(product(stock=1000, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert impact.risk_level == RiskLevel.none
    assert impact.gap_days == 0 and impact.units_short == 0


# ---------- Boundaries ----------


# Running out on the day stock arrives is no gap, but zero spare days: low.
def test_stockout_on_available_date_is_low():
    impact = assess_product(product(stock=80, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert impact.stockout_date == impact.available_date
    assert impact.gap_days == 0 and impact.units_short == 0
    assert impact.risk_level == RiskLevel.low


# Two days spare is still low.
def test_two_days_spare_is_low():
    impact = assess_product(product(stock=100, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert (impact.stockout_date - impact.available_date).days == 2
    assert impact.risk_level == RiskLevel.low


# Exactly three days spare is none.
def test_three_days_spare_is_none():
    impact = assess_product(product(stock=110, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert (impact.stockout_date - impact.available_date).days == 3
    assert impact.risk_level == RiskLevel.none


# Running out one day before arrival is medium, one unit-day short.
def test_one_day_gap_is_medium():
    impact = assess_product(product(stock=70, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert impact.gap_days == 1 and impact.units_short == 10
    assert impact.risk_level == RiskLevel.medium


# ---------- Edge cases ----------


# Nothing selling means nothing runs out, even with no stock and no ETA.
@pytest.mark.parametrize("stock", [0, 50])
@pytest.mark.parametrize("eta", [None, date(2026, 12, 10)])
def test_zero_sales_rate_is_none(stock, eta):
    impact = assess_product(product(stock=stock, rate=0, promo=day(1)), eta, TODAY, DEFAULT)
    assert impact.stockout_date is None
    assert impact.risk_level == RiskLevel.none
    assert impact.gap_days == 0 and impact.units_short == 0


# No stock while selling means out of stock today.
def test_zero_stock_is_out_today():
    impact = assess_product(product(stock=0, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert impact.stockout_date == TODAY
    assert impact.gap_days == 8 and impact.units_short == 80
    assert impact.risk_level == RiskLevel.medium


# An oversold (negative) shelf is treated as empty.
def test_negative_stock_counts_as_empty():
    impact = assess_product(product(stock=-5, rate=10), eta_available_on(8), TODAY, DEFAULT)
    assert impact.stockout_date == TODAY and impact.units_short == 80


# A negative sales rate is bad data, not a forecast.
def test_negative_sales_rate_is_rejected():
    with pytest.raises(ValueError):
        product(rate=-1)


# Missing ETA: the stockout date is still known, but the gap is not.
def test_missing_eta_is_unknown():
    impact = assess_product(product(stock=50, rate=10, promo=day(2)), None, TODAY, DEFAULT)
    assert impact.risk_level == RiskLevel.unknown
    assert impact.available_date is None
    assert impact.stockout_date == day(3)  # the promo still speeds up the stockout: 20 sold, then 30 at 30/day
    assert impact.gap_days is None and impact.units_short is None


# Partial days of cover round down: 25 units at 10/day run out during day 2.
def test_fractional_cover_runs_out_on_the_partial_day():
    impact = assess_product(product(stock=25, rate=10), eta_available_on(4), TODAY, DEFAULT)
    assert impact.stockout_date == day(2)
    assert impact.gap_days == 2
    assert impact.units_short == 15


# Shortfall in units rounds up: 2.5 units short is 3 units to find.
def test_units_short_rounds_up():
    impact = assess_product(product(stock=10, rate=2.5), eta_available_on(5), TODAY, DEFAULT)
    assert impact.units_short == 3  # 12.5 demanded, 10 on hand


# Decimal rates do not suffer float error: 30 units at 0.1/day last exactly 300 days.
def test_decimal_rate_has_no_float_drift():
    impact = assess_product(product(stock=30, rate=0.1), date(2027, 9, 23), TODAY, DEFAULT)
    assert impact.stockout_date == day(300)


# An ETA already past leaves no demand window, so nothing is short.
def test_eta_in_the_past_is_not_short():
    impact = assess_product(product(stock=0, rate=10), day(-10), TODAY, DEFAULT)
    assert impact.units_short == 0 and impact.gap_days == 0
    assert impact.risk_level == RiskLevel.none


# ---------- Promotions ----------


# A promo on or after the available date does not change the forecast.
@pytest.mark.parametrize("offset", [0, 5])
def test_promo_on_or_after_available_is_ignored(offset):
    available = 8
    impact = assess_product(product(stock=50, rate=10, promo=day(available + offset)), eta_available_on(available), TODAY, DEFAULT)
    assert impact.promo_date is None
    assert impact.stockout_date == day(5)
    assert impact.risk_level == RiskLevel.medium


# A promo date already past is stale data and is ignored.
def test_past_promo_is_ignored():
    impact = assess_product(product(stock=50, rate=10, promo=day(-1)), eta_available_on(8), TODAY, DEFAULT)
    assert impact.promo_date is None
    assert impact.risk_level == RiskLevel.medium


# A promo starting today applies from today.
def test_promo_today_applies_from_today():
    impact = assess_product(product(stock=60, rate=10, promo=TODAY), eta_available_on(8), TODAY, DEFAULT)
    assert impact.stockout_date == day(2)
    assert impact.units_short == 30 * 8 - 60
    assert impact.risk_level == RiskLevel.high


# Stock lasting through arrival is not high just because a promo is coming.
def test_promo_without_a_gap_is_not_high():
    impact = assess_product(product(stock=1000, rate=10, promo=day(2)), eta_available_on(8), TODAY, DEFAULT)
    assert impact.promo_date == day(2)
    assert impact.risk_level == RiskLevel.none


# The promo multiplier comes from config.
def test_promo_factor_is_configurable():
    config = ImpactConfig(promo_factor=2)
    impact = assess_product(product(stock=0, rate=10, promo=day(4)), eta_available_on(8), TODAY, config)
    assert impact.units_short == 10 * 4 + 20 * 4


# Config values that make no sense are rejected.
@pytest.mark.parametrize(
    "kwargs", [{"customs_buffer_days": -1}, {"delivery_buffer_days": -1}, {"promo_factor": 0}, {"promo_factor": -2}]
)
def test_invalid_config_is_rejected(kwargs):
    with pytest.raises(ValueError):
        ImpactConfig(**kwargs)


# ---------- Several products ----------


# Every product is assessed, and the worst risk wins for the shipment.
def test_multiple_products_worst_risk_wins():
    products = [
        product(stock=1000, rate=10, product_id=1),  # none
        product(stock=30, rate=10, promo=day(1), product_id=2),  # high
        product(stock=50, rate=10, product_id=3),  # medium
    ]
    impacts = assess_products(products, eta_available_on(8), TODAY, DEFAULT)
    assert [i.product_id for i in impacts] == [1, 2, 3]
    assert [i.risk_level for i in impacts] == [RiskLevel.none, RiskLevel.high, RiskLevel.medium]
    assert worst_risk(i.risk_level for i in impacts) == RiskLevel.high


# Severity order: high > medium > unknown > low > none.
@pytest.mark.parametrize(
    "levels, expected",
    [
        ([RiskLevel.none, RiskLevel.low], RiskLevel.low),
        ([RiskLevel.low, RiskLevel.unknown], RiskLevel.unknown),
        ([RiskLevel.unknown, RiskLevel.medium], RiskLevel.medium),
        ([RiskLevel.medium, RiskLevel.high, RiskLevel.none], RiskLevel.high),
        ([RiskLevel.none], RiskLevel.none),
    ],
)
def test_worst_risk_ordering(levels, expected):
    assert worst_risk(levels) == expected


# A shipment with no products has no risk.
def test_worst_risk_of_nothing_is_none():
    assert worst_risk([]) == RiskLevel.none
