"""GET /api/orders: every order of the signed-in user, shaped for the dashboard timeline."""

from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.main import app
from app.models import (
    Contact,
    ContactRole,
    IntakeConversation,
    POItem,
    Product,
    PurchaseOrder,
    Shipment,
    ShipmentStatus,
    Task,
    TaskStatus,
)


@pytest.fixture
def as_user(db):
    """Returns a function that makes requests as the given Clerk user, on the rolled-back session."""
    app.dependency_overrides[get_session] = lambda: db

    # Switch the signed-in user for subsequent requests.
    def sign_in(user_id: str) -> TestClient:
        app.dependency_overrides[require_user] = lambda: user_id
        return TestClient(app)

    yield sign_in
    app.dependency_overrides.clear()


# A booked order: PO with items, a shipment, two tasks, and the conversation it came from.
def seed_booked(db, user_id="user_a", po_number="PO-1042", ready=date(2026, 12, 15), status=ShipmentStatus.booked):
    supplier = Contact(user_id=user_id, name="Li Wei", email=f"{po_number}@yantian.example", company="Yantian Cookware", role=ContactRole.factory)
    product = Product(user_id=user_id, sku=f"SKU-{po_number}", name="Dutch oven 5qt red")
    db.add_all([supplier, product])
    db.flush()
    po = PurchaseOrder(po_number=po_number, user_id=user_id, supplier_id=supplier.id, expected_ready_date=ready)
    db.add(po)
    db.flush()
    db.add_all([POItem(po_id=po.id, product_id=product.id, quantity=2000), POItem(po_id=po.id, product_id=product.id, quantity=500)])
    shipment = Shipment(po_id=po.id, status=status)
    db.add(shipment)
    db.flush()
    db.add_all(
        [
            Task(shipment_id=shipment.id, party_id=None, description="Booking confirmation",
                 due_at=datetime(2026, 12, 15, 17, tzinfo=UTC), auto_followup=False),
            Task(shipment_id=shipment.id, party_id=supplier.id, description="Commercial invoice",
                 due_at=datetime(2026, 12, 13, 17, tzinfo=UTC), status=TaskStatus.done),
        ]
    )
    conv = IntakeConversation(user_id=user_id, title=po_number, shipment_id=shipment.id)
    db.add(conv)
    db.flush()
    return conv


# A draft order: a conversation with no shipment yet.
def seed_draft(db, user_id="user_a", title="Ningbo Glassworks"):
    conv = IntakeConversation(user_id=user_id, title=title)
    db.add(conv)
    db.flush()
    return conv


# A booked order carries what the timeline plots: supplier, units, stage, ready date and its deadlines.
def test_booked_order_has_timeline_fields(as_user, db):
    conv = seed_booked(db)
    [order] = as_user("user_a").get("/api/orders").json()
    assert order["conversation_id"] == conv.id
    assert (order["stage"], order["title"], order["po_number"]) == ("booked", "PO-1042", "PO-1042")
    assert (order["supplier_name"], order["units"], order["expected_ready_date"]) == ("Yantian Cookware", 2500, "2026-12-15")
    assert order["tasks"] == [
        {"description": "Commercial invoice", "party_name": "Yantian Cookware", "due_at": "2026-12-13T17:00:00Z", "status": "done"},
        {"description": "Booking confirmation", "party_name": None, "due_at": "2026-12-15T17:00:00Z", "status": "waiting"},
    ]


# A draft appears with its title and no dates.
def test_draft_order_has_no_dates(as_user, db):
    conv = seed_draft(db)
    [order] = as_user("user_a").get("/api/orders").json()
    assert (order["conversation_id"], order["stage"], order["title"]) == (conv.id, "draft", "Ningbo Glassworks")
    assert (order["po_number"], order["expected_ready_date"], order["tasks"]) == (None, None, [])


# The stage follows the shipment's status as it moves.
def test_stage_follows_shipment_status(as_user, db):
    seed_booked(db, status=ShipmentStatus.customs_hold)
    assert as_user("user_a").get("/api/orders").json()[0]["stage"] == "customs_hold"


# Booked orders come first, soonest ready date first; drafts follow.
def test_orders_are_sorted_booked_by_ready_date_then_drafts(as_user, db):
    seed_draft(db, title="Draft A")
    seed_booked(db, po_number="PO-2", ready=date(2026, 12, 20))
    seed_booked(db, po_number="PO-1", ready=date(2026, 12, 10))
    seed_booked(db, po_number="PO-3", ready=None)
    titles = [o["title"] for o in as_user("user_a").get("/api/orders").json()]
    assert titles == ["PO-1", "PO-2", "PO-3", "Draft A"]


# Nobody sees another user's orders.
def test_orders_are_private(as_user, db):
    seed_booked(db, user_id="user_b", po_number="PO-B")
    seed_draft(db, user_id="user_b")
    assert as_user("user_a").get("/api/orders").json() == []


# The number of queries does not grow with the number of orders.
def test_query_count_is_constant(as_user, db):
    client = as_user("user_a")

    # Count SQL statements run while listing orders.
    def statements() -> int:
        seen = []
        listener = lambda *args: seen.append(1)  # noqa: E731
        event.listen(db.bind, "before_cursor_execute", listener)
        try:
            assert client.get("/api/orders").status_code == 200
        finally:
            event.remove(db.bind, "before_cursor_execute", listener)
        return len(seen)

    seed_booked(db, po_number="PO-1")
    one = statements()
    for n in range(2, 7):
        seed_booked(db, po_number=f"PO-{n}")
    assert statements() == one


# Without a session token nothing is listed.
def test_orders_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/orders").status_code == 401
