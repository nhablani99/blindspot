"""Assessing a shipment: products from its PO, forecast, explanations, and the stored rows (explainer stubbed)."""

from datetime import date

import pytest
from sqlmodel import select

from app.config import Settings
from app.impact.engine import ImpactConfig
from app.impact.explain import Explained, ImpactFacts, PlainImpactExplainer, fallback_explanation
from app.impact.service import assess_shipment, impact_config
from app.models import ImpactAssessment, POItem, Product, PurchaseOrder, RiskLevel, Shipment, ShipmentStatus
from tests.test_intake_graph import seed_shipment

TODAY = date(2026, 12, 1)


class StubExplainer:
    """Records what it was asked to explain and answers with a marker per product."""

    def __init__(self):
        self.calls: list[list[ImpactFacts]] = []

    # Return "explained <id>" and one action for every product.
    def __call__(self, facts: list[ImpactFacts], promo_factor: float) -> dict[int, Explained]:
        self.calls.append(facts)
        return {f.impact.product_id: Explained(f"explained {f.impact.product_id}", ("enable_preorders",)) for f in facts}


# A product and a line for it on the shipment's PO.
def add_line(db, shipment: Shipment, sku: str, stock=100, rate=10.0, promo=None, quantity=500) -> Product:
    product = Product(user_id=db.get(PurchaseOrder, shipment.po_id).user_id, sku=sku, name=f"Product {sku}", stock_on_hand=stock, daily_sales_rate=rate, next_promo_date=promo)
    db.add(product)
    db.flush()
    db.add(POItem(po_id=shipment.po_id, product_id=product.id, quantity=quantity))
    db.flush()
    return product


# A shipment arriving Dec 10 (stock available Dec 14), with a fresh PO.
def arriving_shipment(db, po_number="PO-1042") -> Shipment:
    shipment = seed_shipment(db, po_number=po_number)
    shipment.current_eta = date(2026, 12, 10)
    db.add(shipment)
    db.flush()
    return shipment


# The stored rows for a shipment, by product id.
def stored(db, shipment: Shipment) -> dict[int, ImpactAssessment]:
    rows = db.exec(select(ImpactAssessment).where(ImpactAssessment.shipment_id == shipment.id)).all()
    return {r.product_id: r for r in rows}


# One row per product with the computed numbers and the explainer's words.
def test_assess_stores_one_row_per_product(db):
    shipment = arriving_shipment(db)
    oven = add_line(db, shipment, "OVEN", stock=100, rate=10, promo=date(2026, 12, 5))
    apron = add_line(db, shipment, "APRON", stock=5000, rate=10)
    explainer = StubExplainer()

    rows = assess_shipment(db, shipment.id, explainer=explainer, today=TODAY, config=ImpactConfig())

    assert {r.product_id for r in rows} == {oven.id, apron.id}
    by_product = stored(db, shipment)
    high = by_product[oven.id]
    assert (high.risk_level, high.stockout_date, high.available_date, high.gap_days, high.units_short) == (
        RiskLevel.high, date(2026, 12, 7), date(2026, 12, 14), 7, 210,
    )
    assert high.explanation == f"explained {oven.id}"
    assert high.suggested_actions == ["enable_preorders"]
    assert by_product[apron.id].risk_level == RiskLevel.none
    [facts] = explainer.calls
    assert [(f.name, f.impact.product_id) for f in facts] == [("Product OVEN", oven.id), ("Product APRON", apron.id)]


# Running again replaces the rows: no duplicates, and the new ETA shows.
def test_reassessing_replaces_the_rows(db):
    shipment = arriving_shipment(db)
    oven = add_line(db, shipment, "OVEN", stock=50, rate=10)
    assess_shipment(db, shipment.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())
    assert stored(db, shipment)[oven.id].risk_level == RiskLevel.medium

    shipment.current_eta = date(2026, 12, 1)  # earlier arrival: available Dec 5, stock lasts to Dec 6
    db.add(shipment)
    assess_shipment(db, shipment.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())

    rows = stored(db, shipment)
    assert list(rows) == [oven.id]
    assert rows[oven.id].risk_level == RiskLevel.low


# Assessing one shipment leaves another's rows alone.
def test_other_shipments_are_untouched(db):
    first, second = arriving_shipment(db, "PO-1"), arriving_shipment(db, "PO-2")
    add_line(db, first, "A")
    add_line(db, second, "B")
    assess_shipment(db, first.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())
    assess_shipment(db, second.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())
    assess_shipment(db, first.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())
    assert len(stored(db, first)) == 1 and len(stored(db, second)) == 1


# The same product on two lines of a PO is assessed once.
def test_product_on_two_lines_is_assessed_once(db):
    shipment = arriving_shipment(db)
    oven = add_line(db, shipment, "OVEN")
    db.add(POItem(po_id=shipment.po_id, product_id=oven.id, quantity=20))
    db.flush()
    rows = assess_shipment(db, shipment.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())
    assert [r.product_id for r in rows] == [oven.id]


# No ETA: an unknown row with no available date, gap or shortfall.
def test_missing_eta_stores_unknown(db):
    shipment = seed_shipment(db)
    oven = add_line(db, shipment, "OVEN", stock=50, rate=10)
    assess_shipment(db, shipment.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())
    row = stored(db, shipment)[oven.id]
    assert row.risk_level == RiskLevel.unknown
    assert (row.available_date, row.gap_days, row.units_short) == (None, None, None)
    assert row.stockout_date == date(2026, 12, 6)


# A delivered shipment has nothing left to forecast: old rows go and the explainer is not asked.
def test_delivered_shipment_clears_its_rows(db):
    shipment = arriving_shipment(db)
    add_line(db, shipment, "OVEN", stock=50)
    assess_shipment(db, shipment.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())
    shipment.status = ShipmentStatus.delivered
    db.add(shipment)
    explainer = StubExplainer()
    assert assess_shipment(db, shipment.id, explainer=explainer, today=TODAY, config=ImpactConfig()) == []
    assert stored(db, shipment) == {} and explainer.calls == []


# A PO with no lines yet stores nothing and asks the explainer nothing.
def test_shipment_without_products_stores_nothing(db):
    shipment = arriving_shipment(db)
    explainer = StubExplainer()
    assert assess_shipment(db, shipment.id, explainer=explainer, today=TODAY, config=ImpactConfig()) == []
    assert explainer.calls == []


# A product with a negative sales rate is bad data: it is skipped and the rest are still assessed.
def test_product_with_bad_sales_rate_is_skipped(db, caplog):
    shipment = arriving_shipment(db)
    bad = add_line(db, shipment, "BAD", rate=-1)
    good = add_line(db, shipment, "GOOD", stock=50)
    rows = assess_shipment(db, shipment.id, explainer=StubExplainer(), today=TODAY, config=ImpactConfig())
    assert [r.product_id for r in rows] == [good.id]
    assert list(stored(db, shipment)) == [good.id]
    assert f"impact_product_skipped shipment_id={shipment.id} product_id={bad.id}" in caplog.text


# Buffers and the promo factor come from the configured settings.
def test_assess_uses_configured_buffers(db):
    shipment = arriving_shipment(db)
    oven = add_line(db, shipment, "OVEN", stock=1000)
    config = ImpactConfig(customs_buffer_days=10, delivery_buffer_days=2)
    assess_shipment(db, shipment.id, explainer=StubExplainer(), today=TODAY, config=config)
    assert stored(db, shipment)[oven.id].available_date == date(2026, 12, 22)


# The plain explainer stores the plain-code sentence and no actions.
def test_plain_explainer_stores_fallback_text(db):
    shipment = arriving_shipment(db)
    oven = add_line(db, shipment, "OVEN", stock=50)
    [row] = assess_shipment(db, shipment.id, explainer=PlainImpactExplainer(), today=TODAY, config=ImpactConfig())
    assert row.explanation.startswith("Runs out Dec 6")
    assert row.suggested_actions == []


# Settings map onto the engine's config.
def test_impact_config_reads_settings():
    config = impact_config(Settings(impact_customs_buffer_days=5, impact_delivery_buffer_days=2, impact_promo_factor=2.5))
    assert config == ImpactConfig(customs_buffer_days=5, delivery_buffer_days=2, promo_factor=2.5)


# The fallback sentence the plain explainer uses is the same one Claude failures fall back to.
def test_plain_explainer_matches_fallback(db):
    shipment = arriving_shipment(db)
    add_line(db, shipment, "OVEN", stock=50)
    explainer = StubExplainer()
    assess_shipment(db, shipment.id, explainer=explainer, today=TODAY, config=ImpactConfig())
    [facts] = explainer.calls
    assert PlainImpactExplainer()(facts, 3.0) == {f.impact.product_id: Explained(fallback_explanation(f), ()) for f in facts}
