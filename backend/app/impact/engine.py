"""Stockout risk for the products on an inbound shipment: plain arithmetic, no database, no LLM.

For each product:
  available_date  ETA + customs buffer + delivery buffer (None without an ETA)
  demand          daily_sales_rate per day, times promo_factor from the promo date onward
  stockout_date   the first day with nothing left on the shelf (None when nothing sells)
  units_short     demand from today until available_date, minus stock on hand, rounded up
  gap_days        days from stockout_date to available_date

A promo counts only when it starts on or after today (an older date is stale data) and before
available_date (after that, the new stock covers it). Promos have no end date, so a counted promo
is still running during any gap, which is what makes the risk high.

Arithmetic uses Fraction so a rate like 0.1 does not drift: 30 units at 0.1/day last exactly 300 days.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from typing import Optional

from app.models import RiskLevel

LOW_SPARE_DAYS = 3  # stock that outlasts arrival by fewer days than this is low risk

# Worst first; a shipment's risk is the worst of its products'.
SEVERITY = [RiskLevel.high, RiskLevel.medium, RiskLevel.unknown, RiskLevel.low, RiskLevel.none]


@dataclass(frozen=True)
class ImpactConfig:
    customs_buffer_days: int = 3
    delivery_buffer_days: int = 1
    promo_factor: float = 3.0

    # Reject buffers or a multiplier that would produce nonsense dates.
    def __post_init__(self) -> None:
        if self.customs_buffer_days < 0 or self.delivery_buffer_days < 0:
            raise ValueError("Buffers cannot be negative")
        if self.promo_factor <= 0:
            raise ValueError("The promo factor must be positive")


@dataclass(frozen=True)
class ProductInput:
    product_id: int
    stock_on_hand: int  # a negative (oversold) shelf is treated as empty
    daily_sales_rate: float
    next_promo_date: Optional[date] = None

    # A negative sales rate is bad data, not a forecast.
    def __post_init__(self) -> None:
        if self.daily_sales_rate < 0:
            raise ValueError(f"Product {self.product_id} has a negative sales rate")


@dataclass(frozen=True)
class ProductImpact:
    product_id: int
    risk_level: RiskLevel
    stockout_date: Optional[date]  # None when nothing sells
    available_date: Optional[date]  # None without an ETA
    gap_days: Optional[int]  # None when available_date is unknown
    units_short: Optional[int]  # None when available_date is unknown
    promo_date: Optional[date]  # the promo the forecast counted, if any


# The day the shipment's stock can be sold: ETA plus the customs and delivery buffers.
def available_date(eta: Optional[date], config: ImpactConfig) -> Optional[date]:
    if eta is None:
        return None
    return eta + timedelta(days=config.customs_buffer_days + config.delivery_buffer_days)


# A float as the exact decimal it was written as, so 0.1 is 1/10 and not 0.1000000000000000055.
def _exact(value: float) -> Fraction:
    return Fraction(str(value))


# The promo date if it starts today or later and before the stock is available; else None.
def _counted_promo(promo: Optional[date], today: date, available: Optional[date]) -> Optional[date]:
    if promo is None or promo < today:
        return None
    if available is not None and promo >= available:
        return None
    return promo


# Units demanded from today up to (not including) the given day.
def _demand_until(end: date, today: date, rate: Fraction, factor: Fraction, promo: Optional[date]) -> Fraction:
    if end <= today:
        return Fraction(0)
    if promo is None or promo >= end:
        return rate * (end - today).days
    return rate * (promo - today).days + rate * factor * (end - promo).days


# The first day with nothing left; stock runs at the base rate until the promo, then faster.
def _stockout(stock: Fraction, today: date, rate: Fraction, factor: Fraction, promo: Optional[date]) -> date:
    if promo is not None:
        before_promo = rate * (promo - today).days
        if stock > before_promo:
            return promo + timedelta(days=math.floor((stock - before_promo) / (rate * factor)))
    return today + timedelta(days=math.floor(stock / rate))


# Stockout risk for one product, given the shipment's ETA and today's date.
def assess_product(product: ProductInput, eta: Optional[date], today: date, config: ImpactConfig) -> ProductImpact:
    available = available_date(eta, config)
    rate = _exact(product.daily_sales_rate)
    if rate == 0:
        return ProductImpact(product.product_id, RiskLevel.none, None, available, 0, 0, None)

    factor = _exact(config.promo_factor)
    stock = Fraction(max(product.stock_on_hand, 0))
    promo = _counted_promo(product.next_promo_date, today, available)
    stockout = _stockout(stock, today, rate, factor, promo)

    if available is None:
        return ProductImpact(product.product_id, RiskLevel.unknown, stockout, None, None, None, promo)

    gap_days = max((available - stockout).days, 0)
    units_short = max(math.ceil(_demand_until(available, today, rate, factor, promo) - stock), 0)
    if stockout < available:
        risk = RiskLevel.high if promo is not None else RiskLevel.medium
    elif (stockout - available).days < LOW_SPARE_DAYS:
        risk = RiskLevel.low
    else:
        risk = RiskLevel.none
    return ProductImpact(product.product_id, risk, stockout, available, gap_days, units_short, promo)


# Stockout risk for every product on a shipment, in the order given.
def assess_products(products: Iterable[ProductInput], eta: Optional[date], today: date, config: ImpactConfig) -> list[ProductImpact]:
    return [assess_product(p, eta, today, config) for p in products]


# The most severe of the given levels; none when there are none.
def worst_risk(levels: Iterable[RiskLevel]) -> RiskLevel:
    return min(levels, key=SEVERITY.index, default=RiskLevel.none)
