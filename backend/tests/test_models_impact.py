"""Impact assessments: one stored stockout forecast per product on a shipment."""

from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import Contact, ContactRole, ImpactAssessment, Product, PurchaseOrder, RiskLevel, Shipment


# A shipment on a new PO, and a product, both flushed.
def make_shipment_and_product(db, sku="DO-5QT-RED"):
    supplier = Contact(user_id="user_test", name="Li Wei", email=f"{sku}@yantian.example", role=ContactRole.factory)
    db.add(supplier)
    db.flush()
    po = PurchaseOrder(po_number=f"PO-{sku}", user_id="user_test", supplier_id=supplier.id)
    product = Product(user_id="user_test", sku=sku, name="Dutch oven 5qt red", stock_on_hand=100, daily_sales_rate=10)
    db.add_all([po, product])
    db.flush()
    shipment = Shipment(po_id=po.id, current_eta=date(2026, 12, 10))
    db.add(shipment)
    db.flush()
    return shipment, product


# An assessment for the shipment and product with the given overrides.
def make_assessment(shipment, product, **fields):
    values = dict(
        shipment_id=shipment.id,
        product_id=product.id,
        stockout_date=date(2026, 12, 7),
        available_date=date(2026, 12, 14),
        gap_days=7,
        units_short=210,
        risk_level=RiskLevel.high,
        explanation="Runs out Dec 7, a week before the restock.",
        suggested_actions=["pause_promotion", "enable_preorders"],
    )
    return ImpactAssessment(**{**values, **fields})


# Every column round-trips, including the action list and the risk level.
def test_assessment_round_trips(db):
    shipment, product = make_shipment_and_product(db)
    row = make_assessment(shipment, product)
    db.add(row)
    db.flush()
    db.expire_all()
    stored = db.get(ImpactAssessment, row.id)
    assert stored.risk_level is RiskLevel.high
    assert stored.suggested_actions == ["pause_promotion", "enable_preorders"]
    assert (stored.gap_days, stored.units_short) == (7, 210)
    assert stored.created_at.tzinfo is not None


# Unknown risk (no ETA) stores no available date, gap or shortfall.
def test_unknown_risk_allows_missing_numbers(db):
    shipment, product = make_shipment_and_product(db)
    row = make_assessment(
        shipment, product, risk_level=RiskLevel.unknown, available_date=None, gap_days=None, units_short=None, suggested_actions=[]
    )
    db.add(row)
    db.flush()
    db.expire_all()
    stored = db.get(ImpactAssessment, row.id)
    assert (stored.available_date, stored.gap_days, stored.units_short) == (None, None, None)
    assert stored.suggested_actions == []


# The action list defaults to empty.
def test_actions_default_to_empty(db):
    shipment, product = make_shipment_and_product(db)
    row = ImpactAssessment(shipment_id=shipment.id, product_id=product.id, risk_level=RiskLevel.none, explanation="Covered.")
    db.add(row)
    db.flush()
    db.expire_all()
    assert db.get(ImpactAssessment, row.id).suggested_actions == []


# The risk column rejects values outside RiskLevel.
def test_risk_level_rejects_unknown_values(db):
    shipment, product = make_shipment_and_product(db)
    db.add(make_assessment(shipment, product))
    db.flush()
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE impact_assessments SET risk_level = 'catastrophic'"))


# A shipment holds one assessment per product.
def test_one_assessment_per_shipment_and_product(db):
    shipment, product = make_shipment_and_product(db)
    db.add(make_assessment(shipment, product))
    db.flush()
    db.add(make_assessment(shipment, product))
    with pytest.raises(IntegrityError):
        db.flush()


# Deleting a shipment deletes its assessments.
def test_assessments_go_with_their_shipment(db):
    shipment, product = make_shipment_and_product(db)
    db.add(make_assessment(shipment, product))
    db.flush()
    db.execute(text("DELETE FROM shipments WHERE id = :id"), {"id": shipment.id})
    assert db.execute(text("SELECT count(*) FROM impact_assessments")).scalar() == 0


# A product with assessments cannot be deleted out from under them.
def test_product_with_assessments_cannot_be_deleted(db):
    shipment, product = make_shipment_and_product(db)
    db.add(make_assessment(shipment, product))
    db.flush()
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM products WHERE id = :id"), {"id": product.id})
