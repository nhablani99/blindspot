"""GET /api/shipments and /api/shipments/{id}: the live tracking view, for the shipment's owner only."""

from datetime import UTC, date, datetime

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.models import (
    Contact,
    ContactRole,
    EventType,
    POItem,
    Product,
    PurchaseOrder,
    ImpactAssessment,
    ReviewStatus,
    RiskLevel,
    ShipmentStatus,
    Task,
    TaskStatus,
    TimelineEvent,
)
from tests.test_intake_graph import seed_shipment
from tests.test_notifications import as_user, seed_update  # noqa: F401  (as_user is a fixture)


# Give a shipment's PO lines: (product name, quantity) pairs.
def add_items(db, shipment, lines):
    for i, (name, quantity) in enumerate(lines):
        product = Product(user_id=db.get(PurchaseOrder, shipment.po_id).user_id, sku=f"SKU-{shipment.id}-{i}", name=name)
        db.add(product)
        db.flush()
        db.add(POItem(po_id=shipment.po_id, product_id=product.id, quantity=quantity))
    db.flush()


# An accepted fact on the shipment's timeline, from the given update (or none).
def add_event(db, shipment, description, occurred_at, update=None, event_type=EventType.eta_change):
    event = TimelineEvent(
        shipment_id=shipment.id,
        update_id=update.id if update else None,
        event_type=event_type,
        description=description,
        occurred_at=occurred_at,
    )
    db.add(event)
    db.flush()
    return event


# ---------- List ----------


# Each card carries its PO, main product, status and ETA.
def test_list_shows_card_fields(as_user, db):  # noqa: F811
    shipment = seed_shipment(db, po_number="PO-1042")
    shipment.status, shipment.current_eta = ShipmentStatus.in_transit, date(2026, 12, 4)
    db.add(shipment)
    add_items(db, shipment, [("Dutch oven 5qt red", 2000)])
    [card] = as_user("user_a").get("/api/shipments").json()
    assert card == {
        "id": shipment.id,
        "po_number": "PO-1042",
        "product": "Dutch oven 5qt red",
        "more_products": 0,
        "status": "in_transit",
        "current_eta": "2026-12-04",
        "risk_level": None,
    }


# A PO with several lines names the one with the most units and counts the rest.
def test_list_names_the_largest_line_and_counts_the_rest(as_user, db):  # noqa: F811
    shipment = seed_shipment(db)
    add_items(db, shipment, [("Lid 5qt", 500), ("Dutch oven 5qt red", 2000), ("Trivet", 300)])
    [card] = as_user("user_a").get("/api/shipments").json()
    assert (card["product"], card["more_products"]) == ("Dutch oven 5qt red", 2)


# A shipment whose PO has no lines yet still lists, without a product.
def test_list_without_items_has_no_product(as_user, db):  # noqa: F811
    seed_shipment(db)
    [card] = as_user("user_a").get("/api/shipments").json()
    assert (card["product"], card["more_products"]) == (None, 0)


# Soonest ETA first, shipments without an ETA last, ties by PO number.
def test_list_sorts_by_eta_with_undated_last(as_user, db):  # noqa: F811
    for po, eta in [("PO-3", None), ("PO-2", date(2026, 12, 20)), ("PO-1", date(2026, 12, 20)), ("PO-4", date(2026, 12, 1))]:
        s = seed_shipment(db, po_number=po)
        s.current_eta = eta
        db.add(s)
    db.flush()
    cards = as_user("user_a").get("/api/shipments").json()
    assert [c["po_number"] for c in cards] == ["PO-4", "PO-1", "PO-2", "PO-3"]


# Other users' shipments never appear; a user with none gets an empty list.
def test_list_shows_only_the_users_shipments(as_user, db):  # noqa: F811
    seed_shipment(db, po_number="PO-9", user_id="user_b")
    assert as_user("user_a").get("/api/shipments").json() == []


# Without a session token nothing is listed.
def test_list_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/shipments").status_code == 401


# ---------- Detail ----------


# The facts panel: status, PO, supplier, dates, vessel, every reference number and the items.
def test_detail_shows_shipment_facts(as_user, db):  # noqa: F811
    shipment = seed_shipment(db, po_number="PO-1042", container_no="MSKU7731026")
    shipment.status, shipment.current_eta, shipment.last_free_day = ShipmentStatus.at_port, date(2026, 12, 4), date(2026, 12, 9)
    shipment.vessel, shipment.booking_no, shipment.bl_no = "MSC Aurora", "BK-55120", "MEDU4412093"
    db.add(shipment)
    add_items(db, shipment, [("Dutch oven 5qt red", 2000)])
    body = as_user("user_a").get(f"/api/shipments/{shipment.id}").json()
    assert body["id"] == shipment.id
    assert (body["po_number"], body["supplier_name"], body["status"]) == ("PO-1042", "Yantian Cookware", "at_port")
    assert (body["current_eta"], body["last_free_day"]) == ("2026-12-04", "2026-12-09")
    assert (body["vessel"], body["container_no"], body["booking_no"], body["bl_no"]) == (
        "MSC Aurora", "MSKU7731026", "BK-55120", "MEDU4412093",
    )
    assert body["items"] == [{"name": "Dutch oven 5qt red", "quantity": 2000}]


# The timeline is newest first, and each fact points at the email it came from.
def test_detail_timeline_is_newest_first_with_source_email(as_user, db):  # noqa: F811
    older_update, shipment = seed_update(db)
    newer_update, _ = seed_update(db, event_type=EventType.customs_hold, shipment=shipment)
    for u in (older_update, newer_update):
        u.status = ReviewStatus.accepted
        db.add(u)
    add_event(db, shipment, "Rolled to MSC Aurora", datetime(2026, 11, 20, 9, tzinfo=UTC), older_update)
    add_event(db, shipment, "Customs hold", datetime(2026, 11, 26, 9, tzinfo=UTC), newer_update, EventType.customs_hold)
    timeline = as_user("user_a").get(f"/api/shipments/{shipment.id}").json()["timeline_events"]
    assert [(e["description"], e["email_id"]) for e in timeline] == [
        ("Customs hold", newer_update.email_id),
        ("Rolled to MSC Aurora", older_update.email_id),
    ]
    assert timeline[0]["event_type"] == "customs_hold"


# A fact whose update was deleted keeps its place on the timeline, without a source link.
def test_detail_timeline_event_without_update_has_no_email(as_user, db):  # noqa: F811
    shipment = seed_shipment(db)
    add_event(db, shipment, "Booked by phone", datetime(2026, 11, 18, 9, tzinfo=UTC))
    [event] = as_user("user_a").get(f"/api/shipments/{shipment.id}").json()["timeline_events"]
    assert event["email_id"] is None


# Only tasks still open are listed (done ones are not), soonest due first, with who we wait on.
def test_detail_lists_open_tasks_only(as_user, db):  # noqa: F811
    shipment = seed_shipment(db)
    broker = Contact(user_id=db.get(PurchaseOrder, shipment.po_id).user_id, name="Ana Ruiz", email="ana@clearpath.example", company="ClearPath Customs", role=ContactRole.broker)
    db.add(broker)
    db.flush()
    due = lambda day: datetime(2026, 12, day, 17, tzinfo=UTC)  # noqa: E731
    db.add_all(
        [
            Task(shipment_id=shipment.id, party_id=broker.id, description="Customs entry", due_at=due(6), status=TaskStatus.overdue),
            Task(shipment_id=shipment.id, party_id=None, description="Booking confirmation", due_at=due(2)),
            Task(shipment_id=shipment.id, party_id=None, description="Commercial invoice", due_at=due(1), status=TaskStatus.done),
        ]
    )
    db.flush()
    tasks = as_user("user_a").get(f"/api/shipments/{shipment.id}").json()["tasks"]
    assert [(t["description"], t["party_name"], t["status"]) for t in tasks] == [
        ("Booking confirmation", None, "waiting"),
        ("Customs entry", "ClearPath Customs", "overdue"),
    ]


# Someone else's shipment, or one that does not exist, is a 404.
def test_detail_of_someone_elses_shipment_returns_404(as_user, db):  # noqa: F811
    theirs = seed_shipment(db, po_number="PO-9", user_id="user_b")
    client = as_user("user_a")
    assert client.get(f"/api/shipments/{theirs.id}").status_code == 404
    assert client.get("/api/shipments/999999").status_code == 404


# Without a session token nothing is shown.
def test_detail_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/shipments/1").status_code == 401


# ---------- Impact ----------


# A stored forecast row for one of the shipment's products.
def add_assessment(db, shipment, name, risk, sku=None, **fields):
    product = Product(user_id=db.get(PurchaseOrder, shipment.po_id).user_id, sku=sku or f"IMP-{shipment.id}-{name}", name=name)
    db.add(product)
    db.flush()
    row = ImpactAssessment(
        shipment_id=shipment.id,
        product_id=product.id,
        risk_level=risk,
        explanation=fields.pop("explanation", f"{name} explained"),
        suggested_actions=fields.pop("suggested_actions", []),
        created_at=fields.pop("created_at", datetime(2026, 11, 28, 3, 0, tzinfo=UTC)),
        **fields,
    )
    db.add(row)
    db.flush()
    return product


# The card shows the worst risk across the shipment's products.
def test_list_card_shows_the_worst_risk(as_user, db):  # noqa: F811
    shipment = seed_shipment(db)
    add_assessment(db, shipment, "Apron", RiskLevel.none)
    add_assessment(db, shipment, "Oven", RiskLevel.high)
    add_assessment(db, shipment, "Lid", RiskLevel.unknown)
    [card] = as_user("user_a").get("/api/shipments").json()
    assert card["risk_level"] == "high"


# Each card has its own shipment's risk; a shipment never assessed has none.
def test_list_risk_is_per_shipment(as_user, db):  # noqa: F811
    assessed, fresh = seed_shipment(db, po_number="PO-1"), seed_shipment(db, po_number="PO-2")
    add_assessment(db, assessed, "Oven", RiskLevel.medium)
    cards = {c["po_number"]: c for c in as_user("user_a").get("/api/shipments").json()}
    assert (cards["PO-1"]["risk_level"], cards["PO-2"]["risk_level"]) == ("medium", None)


# The detail carries every product's forecast, worst first, with when it was made.
def test_detail_shows_impact_worst_first(as_user, db):  # noqa: F811
    shipment = seed_shipment(db)
    add_assessment(db, shipment, "Apron", RiskLevel.none, stockout_date=date(2027, 2, 1), available_date=date(2026, 12, 14), gap_days=0, units_short=0)
    oven = add_assessment(
        db, shipment, "Oven", RiskLevel.high,
        stockout_date=date(2026, 12, 7), available_date=date(2026, 12, 14), gap_days=7, units_short=210,
        explanation="Sells out Dec 7 during the promo.", suggested_actions=["pause_promotion", "enable_preorders"],
        created_at=datetime(2026, 11, 28, 4, 0, tzinfo=UTC),
    )
    add_assessment(db, shipment, "Lid", RiskLevel.low, stockout_date=date(2026, 12, 15), available_date=date(2026, 12, 14), gap_days=0, units_short=0)
    body = as_user("user_a").get(f"/api/shipments/{shipment.id}").json()
    assert body["risk_level"] == "high"
    assert body["impact_assessed_at"] == "2026-11-28T04:00:00Z"
    assert [p["name"] for p in body["impact"]] == ["Oven", "Lid", "Apron"]
    assert body["impact"][0] == {
        "product_id": oven.id,
        "name": "Oven",
        "risk_level": "high",
        "stockout_date": "2026-12-07",
        "available_date": "2026-12-14",
        "gap_days": 7,
        "units_short": 210,
        "explanation": "Sells out Dec 7 during the promo.",
        "suggested_actions": ["pause_promotion", "enable_preorders"],
    }


# Unknown numbers stay null rather than zero.
def test_detail_impact_keeps_unknowns_null(as_user, db):  # noqa: F811
    shipment = seed_shipment(db)
    add_assessment(db, shipment, "Trivet", RiskLevel.unknown, stockout_date=date(2026, 12, 4))
    [row] = as_user("user_a").get(f"/api/shipments/{shipment.id}").json()["impact"]
    assert (row["available_date"], row["gap_days"], row["units_short"]) == (None, None, None)


# A shipment never assessed has no impact and no risk.
def test_detail_without_assessment_has_empty_impact(as_user, db):  # noqa: F811
    shipment = seed_shipment(db)
    body = as_user("user_a").get(f"/api/shipments/{shipment.id}").json()
    assert (body["risk_level"], body["impact_assessed_at"], body["impact"]) == (None, None, [])
