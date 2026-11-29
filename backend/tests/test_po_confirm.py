"""POST /api/po/confirm: saves the PO, matches supplier and products, opens a shipment and its tasks."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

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
)


@pytest.fixture
def client(db):
    """A signed-in client using the rolled-back test session."""
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[require_user] = lambda: "user_test"
    yield TestClient(app)
    app.dependency_overrides.clear()


# Seed the supplier the example PO refers to, owned by `user_id`.
def seed_supplier(db, user_id="user_test"):
    supplier = Contact(
        user_id=user_id, name="Li Wei", email="sales@yantian-cookware.cn", company="Yantian Cookware", role=ContactRole.factory
    )
    db.add(supplier)
    db.flush()
    return supplier


# Seed one product, owned by `user_id`.
def seed_product(db, sku="DO-5QT-RED", name="Dutch oven 5qt red", user_id="user_test"):
    product = Product(user_id=user_id, sku=sku, name=name)
    db.add(product)
    db.flush()
    return product


# A confirm body for PO-1042, with overridable fields.
def po_body(**overrides):
    body = {
        "po_number": "PO-1042",
        "supplier_name": "Yantian Cookware Co., Ltd.",
        "items": [{"sku": "DO-5QT-RED", "name": "Dutch oven", "quantity": 2000}],
        "expected_ready_date": "2026-11-01",
    }
    body.update(overrides)
    return body


# Confirming saves the PO with its items, a booked shipment, and two starting tasks.
def test_confirm_creates_po_items_shipment_and_tasks(client, db):
    supplier, product = seed_supplier(db), seed_product(db)
    response = client.post("/api/po/confirm", json=po_body())
    assert response.status_code == 201
    body = response.json()

    po = db.exec(select(PurchaseOrder).where(PurchaseOrder.po_number == "PO-1042")).one()
    assert (po.user_id, po.supplier_id, po.expected_ready_date) == ("user_test", supplier.id, date(2026, 11, 1))
    items = db.exec(select(POItem).where(POItem.po_id == po.id)).all()
    assert [(i.product_id, i.quantity) for i in items] == [(product.id, 2000)]
    shipment = db.get(Shipment, body["shipment_id"])
    assert (shipment.po_id, shipment.status) == (po.id, ShipmentStatus.booked)
    tasks = db.exec(select(Task).where(Task.shipment_id == shipment.id)).all()
    assert sorted(t.description for t in tasks) == ["Booking confirmation", "Commercial invoice"]


# The response carries what the shipment card shows.
def test_confirm_response_describes_the_new_shipment(client, db):
    seed_supplier(db)
    seed_product(db)
    body = client.post("/api/po/confirm", json=po_body()).json()
    assert body["po_number"] == "PO-1042"
    assert body["status"] == "booked"
    assert body["supplier_name"] == "Yantian Cookware"
    assert body["supplier_created"] is False
    assert body["items"] == [{"sku": "DO-5QT-RED", "name": "Dutch oven 5qt red", "quantity": 2000}]


# The commercial invoice waits on the supplier; the booking waits on nobody yet and is never auto-chased.
def test_confirm_assigns_task_parties(client, db):
    supplier = seed_supplier(db)
    seed_product(db)
    shipment_id = client.post("/api/po/confirm", json=po_body()).json()["shipment_id"]
    tasks = {t.description: t for t in db.exec(select(Task).where(Task.shipment_id == shipment_id))}
    assert (tasks["Commercial invoice"].party_id, tasks["Commercial invoice"].auto_followup) == (supplier.id, True)
    assert (tasks["Booking confirmation"].party_id, tasks["Booking confirmation"].auto_followup) == (None, False)


# Due dates follow the ready date: invoice two days before, booking on the day.
def test_confirm_due_dates_follow_ready_date(client, db):
    seed_supplier(db)
    seed_product(db)
    body = client.post("/api/po/confirm", json=po_body()).json()
    due = {t["description"]: datetime.fromisoformat(t["due_at"]).date() for t in body["tasks"]}
    assert due == {"Commercial invoice": date(2026, 10, 30), "Booking confirmation": date(2026, 11, 1)}
    assert body["due_dates_estimated"] is False


# Without a ready date the tasks get placeholder dates two weeks out, flagged as estimates.
def test_confirm_without_ready_date_uses_flagged_placeholder(client, db):
    seed_supplier(db)
    seed_product(db)
    body = client.post("/api/po/confirm", json=po_body(expected_ready_date=None)).json()
    assert body["due_dates_estimated"] is True
    expected = (datetime.now(UTC) + timedelta(days=14)).date()
    assert {datetime.fromisoformat(t["due_at"]).date() for t in body["tasks"]} <= {expected, expected + timedelta(days=1)}


# A SKU that is close to, but not the same as, an existing one creates a new product.
def test_confirm_never_maps_red_onto_blue(client, db):
    seed_supplier(db)
    blue = seed_product(db, sku="DO-5QT-BLU", name="Dutch oven 5qt blue")
    client.post("/api/po/confirm", json=po_body())
    item = db.exec(select(POItem)).one()
    assert item.product_id != blue.id
    assert db.get(Product, item.product_id).sku == "DO-5QT-RED"


# An item without a SKU reuses the product whose name matches.
def test_confirm_item_without_sku_matches_product_by_name(client, db):
    seed_supplier(db)
    product = seed_product(db)
    body = po_body(items=[{"sku": None, "name": "Dutch Oven 5qt Red", "quantity": 10}])
    assert client.post("/api/po/confirm", json=body).status_code == 201
    assert db.exec(select(POItem)).one().product_id == product.id


# An item with no SKU and no matching product cannot become a product.
def test_confirm_new_item_without_sku_returns_422(client, db):
    seed_supplier(db)
    body = po_body(items=[{"sku": None, "name": "Cast iron skillet", "quantity": 10}])
    response = client.post("/api/po/confirm", json=body)
    assert response.status_code == 422
    assert response.json()["detail"]["field"] == "items.0.sku"
    assert db.exec(select(PurchaseOrder)).all() == []


# An unknown supplier with an email becomes a new factory contact.
def test_confirm_creates_unknown_supplier_from_email(client, db):
    body = po_body(supplier_name="Ningbo Glassworks", supplier_email="orders@ningbo-glass.example")
    response = client.post("/api/po/confirm", json=body)
    assert response.status_code == 201
    assert response.json()["supplier_created"] is True
    contact = db.exec(select(Contact).where(Contact.email == "orders@ningbo-glass.example")).one()
    assert (contact.company, contact.role) == ("Ningbo Glassworks", ContactRole.factory)


# Another user's supplier is unknown to this user: they must give an email, and get their own contact.
def test_confirm_never_uses_another_users_supplier(client, db):
    theirs = seed_supplier(db, user_id="someone_else")
    seed_product(db)
    assert client.post("/api/po/confirm", json=po_body()).json()["detail"]["field"] == "supplier_email"
    response = client.post("/api/po/confirm", json=po_body(supplier_email="orders@yantian.example"))
    assert response.status_code == 201
    po = db.exec(select(PurchaseOrder).where(PurchaseOrder.user_id == "user_test")).one()
    mine = db.get(Contact, po.supplier_id)
    assert mine.id != theirs.id
    assert (mine.user_id, mine.email) == ("user_test", "orders@yantian.example")


# Another user's product with the same SKU is not reused: this user gets their own, with their own stock.
def test_confirm_never_uses_another_users_product(client, db):
    seed_supplier(db)
    theirs = seed_product(db, user_id="someone_else")
    assert client.post("/api/po/confirm", json=po_body()).status_code == 201
    [mine] = db.exec(select(Product).where(Product.sku == "DO-5QT-RED", Product.user_id == "user_test")).all()
    assert mine.id != theirs.id
    po = db.exec(select(PurchaseOrder).where(PurchaseOrder.user_id == "user_test")).one()
    assert db.exec(select(POItem.product_id).where(POItem.po_id == po.id)).all() == [mine.id]


# An unknown supplier without an email is refused, and nothing is saved.
def test_confirm_unknown_supplier_without_email_returns_422(client, db):
    response = client.post("/api/po/confirm", json=po_body(supplier_name="Ningbo Glassworks"))
    assert response.status_code == 422
    assert response.json()["detail"]["field"] == "supplier_email"
    assert db.exec(select(PurchaseOrder)).all() == []


# A PO number already on file is a conflict.
def test_confirm_duplicate_po_number_returns_409(client, db):
    seed_supplier(db)
    seed_product(db)
    assert client.post("/api/po/confirm", json=po_body()).status_code == 201
    response = client.post("/api/po/confirm", json=po_body())
    assert response.status_code == 409
    assert len(db.exec(select(Shipment)).all()) == 1


# Another user's PO with the same number neither blocks this user nor is revealed to them.
def test_confirm_po_number_used_by_another_user_succeeds(client, db):
    supplier = seed_supplier(db)
    seed_product(db)
    db.add(PurchaseOrder(po_number="PO-1042", user_id="someone_else", supplier_id=supplier.id))
    db.flush()
    response = client.post("/api/po/confirm", json=po_body())
    assert response.status_code == 201
    owners = db.exec(select(PurchaseOrder.user_id).where(PurchaseOrder.po_number == "PO-1042")).all()
    assert sorted(owners) == ["someone_else", "user_test"]


# Required fields cannot be left empty.
@pytest.mark.parametrize(
    "overrides",
    [{"po_number": ""}, {"supplier_name": ""}, {"items": []}, {"items": [{"sku": "X", "name": "X", "quantity": 0}]}],
)
def test_confirm_missing_required_field_returns_422(client, overrides):
    assert client.post("/api/po/confirm", json=po_body(**overrides)).status_code == 422


# Without a session token nothing is saved.
def test_confirm_without_token_returns_401(monkeypatch, db):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    app.dependency_overrides[get_session] = lambda: db
    try:
        response = TestClient(app).post("/api/po/confirm", json=po_body())
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 401
    assert db.exec(select(PurchaseOrder)).all() == []


# ---------- Linking a confirmed PO to its conversation ----------


# Insert a conversation owned by the given user, with a half-filled draft.
def seed_conversation(db, user_id="user_test"):
    conv = IntakeConversation(user_id=user_id, title="PO-1042", draft={"poNumber": "PO-1042"})
    db.add(conv)
    db.flush()
    return conv


# Confirming from a conversation books it: the thread shows the shipment and drops the draft.
def test_confirm_links_shipment_to_conversation(client, db):
    seed_supplier(db)
    seed_product(db)
    conv = seed_conversation(db)
    created = client.post("/api/po/confirm", json=po_body(conversation_id=conv.id))
    assert created.status_code == 201

    thread = client.get(f"/api/conversations/{conv.id}").json()
    assert thread["status"] == "booked"
    assert thread["draft"] is None
    assert thread["shipment"]["shipment_id"] == created.json()["shipment_id"]
    assert thread["shipment"]["items"] == [{"sku": "DO-5QT-RED", "name": "Dutch oven 5qt red", "quantity": 2000}]
    assert [t["description"] for t in thread["shipment"]["tasks"]] == ["Commercial invoice", "Booking confirmation"]


# Someone else's conversation cannot be booked, and nothing is saved.
def test_confirm_into_another_users_conversation_returns_404(client, db):
    seed_supplier(db)
    seed_product(db)
    conv = seed_conversation(db, user_id="someone_else")
    response = client.post("/api/po/confirm", json=po_body(conversation_id=conv.id))
    assert response.status_code == 404
    assert db.exec(select(PurchaseOrder)).all() == []


# One conversation holds one order: a second confirm into a booked thread is refused.
def test_confirm_into_booked_conversation_returns_409(client, db):
    seed_supplier(db)
    seed_product(db)
    conv = seed_conversation(db)
    assert client.post("/api/po/confirm", json=po_body(conversation_id=conv.id)).status_code == 201
    response = client.post("/api/po/confirm", json=po_body(po_number="PO-1043", conversation_id=conv.id))
    assert response.status_code == 409
    assert len(db.exec(select(Shipment)).all()) == 1
