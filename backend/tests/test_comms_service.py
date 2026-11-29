"""Saving department drafts from a shipment's stored forecast, and discarding stale ones (drafter stubbed)."""

from datetime import date

from sqlmodel import select

from app.comms.draft import Draft, PlainCommsDrafter, ShipmentContext
from app.comms.routing import DepartmentBrief
from app.comms.service import discard_pending_drafts, draft_department_messages
from app.models import Department, EventType, ImpactAssessment, MessageSent, Product, PurchaseOrder, RiskLevel
from tests.test_notifications import seed_update


class StubDrafter:
    """Records what it was asked to draft and answers with a marker body per department."""

    def __init__(self):
        self.calls: list[tuple[ShipmentContext, list[DepartmentBrief]]] = []

    # One "drafted <department>" message per brief.
    def __call__(self, shipment: ShipmentContext, briefs: list[DepartmentBrief]) -> list[Draft]:
        self.calls.append((shipment, briefs))
        return [Draft(b.department, f"subject {b.department.value}", f"drafted {b.department.value}") for b in briefs]


# A product with a stored assessment on the shipment.
def add_assessment(db, shipment, sku, risk=RiskLevel.high, actions=("pause_promotion", "enable_preorders"), promo=date(2026, 12, 5)):
    product = Product(user_id=db.get(PurchaseOrder, shipment.po_id).user_id, sku=sku, name=f"Product {sku}", stock_on_hand=30, daily_sales_rate=10, next_promo_date=promo)
    db.add(product)
    db.flush()
    db.add(
        ImpactAssessment(
            shipment_id=shipment.id,
            product_id=product.id,
            stockout_date=date(2026, 12, 7),
            available_date=date(2026, 12, 14),
            gap_days=7,
            units_short=210,
            risk_level=risk,
            explanation="x",
            suggested_actions=list(actions),
        )
    )
    db.flush()
    return product


# The shipment's department messages.
def drafts(db, shipment) -> list[MessageSent]:
    return db.exec(select(MessageSent).where(MessageSent.shipment_id == shipment.id).order_by(MessageSent.id)).all()


# One draft per department, addressed to the department, linked to the update that caused it.
def test_one_draft_per_department(db):
    update, shipment = seed_update(db)
    add_assessment(db, shipment, "OVEN")
    drafter = StubDrafter()
    saved = draft_department_messages(db, update.id, drafter=drafter)
    assert [(m.department, m.body, m.status, m.recipient_id, m.update_id, m.auto_sent) for m in saved] == [
        (Department.marketing, "drafted marketing", "draft", None, update.id, False),
        (Department.store, "drafted store", "draft", None, update.id, False),
    ]
    assert all(m.id is not None for m in saved)
    assert drafts(db, shipment) == saved


# The drafter is told the PO, container, current ETA and what changed, and each product's stored numbers.
def test_drafter_receives_shipment_and_forecast(db):
    update, shipment = seed_update(db)
    shipment.container_no, shipment.current_eta = "MSKU7731026", date(2026, 12, 10)
    db.add(shipment)
    product = add_assessment(db, shipment, "OVEN")
    drafter = StubDrafter()
    draft_department_messages(db, update.id, drafter=drafter)
    [(context, briefs)] = drafter.calls
    assert context == ShipmentContext("PO-1042", "MSKU7731026", date(2026, 12, 10), update.summary)
    [oven] = briefs[0].products
    assert (oven.product_id, oven.name, oven.gap_days, oven.units_short, oven.promo_date) == (
        product.id, "Product OVEN", 7, 210, date(2026, 12, 5),
    )


# Only medium and high risk products reach anyone; with none, the drafter is not called.
def test_nothing_at_risk_drafts_nothing(db):
    update, shipment = seed_update(db)
    add_assessment(db, shipment, "LID", risk=RiskLevel.low, actions=("expedite_trucking",))
    drafter = StubDrafter()
    assert draft_department_messages(db, update.id, drafter=drafter) == []
    assert drafter.calls == []
    assert drafts(db, shipment) == []


# Pending department drafts from earlier updates are discarded; sent ones, and the current update's, are kept.
def test_discard_pending_drafts(db):
    first, shipment = seed_update(db)
    second, _ = seed_update(db, shipment=shipment, event_type=EventType.eta_change)  # a different email
    add_assessment(db, shipment, "OVEN")
    old = draft_department_messages(db, first.id, drafter=PlainCommsDrafter())
    old[0].status = "sent"
    db.add(old[0])
    current = draft_department_messages(db, second.id, drafter=PlainCommsDrafter())

    assert discard_pending_drafts(db, shipment.id, keep_update_id=second.id) == [first.id]
    db.flush()
    db.expire_all()
    statuses = {m.id: m.status for m in drafts(db, shipment)}
    assert statuses[old[0].id] == "sent"
    assert statuses[old[1].id] == "discarded"
    assert {statuses[m.id] for m in current} == {"draft"}


# Nothing pending, nothing returned.
def test_discard_with_nothing_pending(db):
    update, shipment = seed_update(db)
    assert discard_pending_drafts(db, shipment.id, keep_update_id=update.id) == []
