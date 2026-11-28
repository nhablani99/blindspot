"""Notifications: the signed-in user's pending updates, and reviewing them (accept / reject)."""

from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.impact.explain import PlainImpactExplainer
from app.main import app
from app.updates.routes import get_impact_explainer
from app.models import (
    IntakeConversation,
    ReviewStatus,
    Shipment,
    ShipmentStatus,
    TimelineEvent,
    Update,
    EventType,
)
from tests.test_intake_graph import seed_email, seed_shipment


@pytest.fixture
def as_user(db):
    """Returns a function that makes requests as the given Clerk user, on the rolled-back session."""
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[get_impact_explainer] = PlainImpactExplainer  # accepting never calls Claude here

    # Switch the signed-in user for subsequent requests.
    def sign_in(user_id: str) -> TestClient:
        app.dependency_overrides[require_user] = lambda: user_id
        return TestClient(app)

    yield sign_in
    app.dependency_overrides.clear()


# A pending update on a user's PO-1042 shipment, from an email in their inbox.
def seed_update(
    db,
    user_id="user_a",
    po_number="PO-1042",
    event_type=EventType.vessel_change,
    extracted=None,
    confidence=0.92,
    link_method="fuzzy",
    folder="inbox",
    shipment=None,
):
    shipment = shipment or seed_shipment(db, po_number=po_number, user_id=user_id)
    email = seed_email(db, f"{po_number} {event_type.value} {extracted}", subject=f"{po_number} update", user_id=user_id, folder=folder)
    email.shipment_id, email.link_method, email.link_confidence, email.processed = shipment.id, link_method, 0.95, True
    db.add(email)
    update = Update(
        email_id=email.id,
        shipment_id=shipment.id,
        event_type=event_type,
        summary=f"{po_number}: container rolled to MSC Aurora; new ETA Nov 24",
        extracted=extracted
        if extracted is not None
        else {"new_eta": "2026-11-24", "vessel": "MSC Aurora", "container_no": "MSKU7731026"},
        confidence=confidence,
    )
    db.add(update)
    db.flush()
    return update, shipment


# ---------- Listing ----------


# A pending update comes back with what the card shows: summary, PO, source email and how it was linked.
def test_list_shows_pending_update_with_source(as_user, db):
    update, shipment = seed_update(db)
    conv = IntakeConversation(user_id="user_a", title="PO-1042", shipment_id=shipment.id)
    db.add(conv)
    db.flush()
    [item] = as_user("user_a").get("/api/notifications").json()
    assert (item["id"], item["event_type"], item["po_number"], item["conversation_id"]) == (update.id, "vessel_change", "PO-1042", conv.id)
    assert item["summary"].startswith("PO-1042: container rolled")
    assert item["extracted"]["vessel"] == "MSC Aurora"
    assert item["email"]["subject"] == "PO-1042 update" and item["email"]["folder"] == "inbox"
    assert (item["link_method"], item["link_confidence"]) == ("fuzzy", 0.95)


# A fuzzy link or low confidence asks for a closer look; an exact, confident one does not.
def test_check_closely_flag(as_user, db):
    seed_update(db, po_number="PO-1", link_method="exact", confidence=0.9)
    seed_update(db, po_number="PO-2", link_method="fuzzy", confidence=0.9)
    seed_update(db, po_number="PO-3", link_method="exact", confidence=0.5)
    flags = {i["po_number"]: i["check_closely"] for i in as_user("user_a").get("/api/notifications").json()}
    assert flags == {"PO-1": False, "PO-2": True, "PO-3": True}


# Reviewed updates drop out of the list.
def test_reviewed_updates_are_not_listed(as_user, db):
    update, _ = seed_update(db)
    update.status = ReviewStatus.accepted
    db.add(update)
    db.flush()
    client = as_user("user_a")
    assert client.get("/api/notifications").json() == []


# The pending list comes newest first.
def test_pending_list_is_newest_first(as_user, db):
    seed_update(db, po_number="PO-1")
    seed_update(db, po_number="PO-2")
    client = as_user("user_a")
    assert [i["po_number"] for i in client.get("/api/notifications").json()] == ["PO-2", "PO-1"]


# Nobody sees another user's notifications.
def test_notifications_are_private(as_user, db):
    seed_update(db, user_id="user_b")
    client = as_user("user_a")
    assert client.get("/api/notifications").json() == []


# Without a session token nothing is listed.
def test_notifications_without_token_return_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/notifications").status_code == 401


# ---------- Accept / reject ----------


# Accepting applies the new ETA, vessel and missing container, adds a timeline fact, and closes the update.
def test_accept_applies_update_to_shipment(as_user, db):
    update, shipment = seed_update(db)
    response = as_user("user_a").post(f"/api/updates/{update.id}/decision", json={"decision": "accept"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "accepted"
    assert body["applied"] == {"current_eta": "2026-11-24", "vessel": "MSC Aurora", "container_no": "MSKU7731026"}
    assert body["conflicts"] == []

    db.refresh(shipment)
    assert (shipment.current_eta, shipment.vessel, shipment.container_no) == (date(2026, 11, 24), "MSC Aurora", "MSKU7731026")
    event = db.exec(select(TimelineEvent).where(TimelineEvent.update_id == update.id)).one()
    assert (event.shipment_id, event.event_type, event.description) == (shipment.id, EventType.vessel_change, update.summary)
    db.refresh(update)
    assert update.status == ReviewStatus.accepted and update.reviewed_at is not None


# An ID the shipment already has with a different value is kept, and the clash is reported.
def test_accept_never_overwrites_a_different_existing_id(as_user, db):
    shipment = seed_shipment(db, container_no="TGHU0000001")
    update, _ = seed_update(db, shipment=shipment)
    body = as_user("user_a").post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).json()
    assert body["conflicts"] == [{"field": "container_no", "kept": "TGHU0000001", "ignored": "MSKU7731026"}]
    assert "container_no" not in body["applied"]
    db.refresh(shipment)
    assert shipment.container_no == "TGHU0000001"


# Status moves only when the email states it outright.
@pytest.mark.parametrize(
    ("event", "expected"),
    [
        (EventType.customs_hold, ShipmentStatus.customs_hold),
        (EventType.customs_cleared, ShipmentStatus.cleared),
        (EventType.delivered, ShipmentStatus.delivered),
        (EventType.vessel_change, ShipmentStatus.booked),
    ],
)
def test_accept_moves_status_only_for_explicit_events(as_user, db, event, expected):
    update, shipment = seed_update(db, event_type=event, extracted={})
    as_user("user_a").post(f"/api/updates/{update.id}/decision", json={"decision": "accept"})
    db.refresh(shipment)
    assert shipment.status == expected


# Rejecting closes the update and leaves the shipment and timeline alone.
def test_reject_changes_nothing_on_the_shipment(as_user, db):
    update, shipment = seed_update(db)
    response = as_user("user_a").post(f"/api/updates/{update.id}/decision", json={"decision": "reject"})
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    db.refresh(shipment)
    assert (shipment.current_eta, shipment.vessel, shipment.container_no) == (None, None, None)
    assert db.exec(select(TimelineEvent)).all() == []
    db.refresh(update)
    assert update.status == ReviewStatus.rejected and update.reviewed_at is not None


# An update can only be reviewed once.
@pytest.mark.parametrize("second", ["accept", "reject"])
def test_second_review_returns_409(as_user, db, second):
    update, _ = seed_update(db)
    client = as_user("user_a")
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": "accept"}).status_code == 200
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": second}).status_code == 409


# Another user's update, or one that does not exist, is a 404.
@pytest.mark.parametrize("action", ["accept", "reject"])
def test_reviewing_someone_elses_update_returns_404(as_user, db, action):
    update, shipment = seed_update(db, user_id="user_b")
    client = as_user("user_a")
    assert client.post(f"/api/updates/{update.id}/decision", json={"decision": action}).status_code == 404
    assert client.post("/api/updates/999999/decision", json={"decision": action}).status_code == 404
    db.refresh(update)
    assert update.status == ReviewStatus.pending


# ---------- Accept never moves a shipment backwards ----------


# Seed an update whose email was received at the given moment.
def seed_update_at(db, received_at, **kwargs):
    update, shipment = seed_update(db, **kwargs)
    from app.models import Email

    email = db.get(Email, update.email_id)
    email.received_at = received_at
    db.add(email)
    db.flush()
    return update, shipment


NOV_2 = datetime(2026, 11, 2, 9, 30, tzinfo=UTC)
NOV_27 = datetime(2026, 11, 27, 22, 10, tzinfo=UTC)
NOV_28 = datetime(2026, 11, 28, 1, 40, tzinfo=UTC)


# The reported bug: an older invoice that merely mentions the original vessel must not overwrite
# the vessel set by an accepted "rolled to MSC Aurora" change; the clash is reported instead.
def test_document_mentioning_a_vessel_does_not_overwrite_it(as_user, db):
    client = as_user("user_a")
    rolled, shipment = seed_update_at(db, NOV_2, event_type=EventType.vessel_change, extracted={"vessel": "MSC Aurora", "new_eta": "2026-11-24"})
    client.post(f"/api/updates/{rolled.id}/decision", json={"decision": "accept"})
    invoice, _ = seed_update_at(
        db, datetime(2026, 10, 29, tzinfo=UTC), shipment=shipment, event_type=EventType.document_received,
        extracted={"vessel": "MSC Lena", "bl_no": "MAEU123456789"},
    )
    body = client.post(f"/api/updates/{invoice.id}/decision", json={"decision": "accept"}).json()
    db.refresh(shipment)
    assert shipment.vessel == "MSC Aurora"
    assert shipment.bl_no == "MAEU123456789"  # blanks are still filled
    assert {"field": "vessel", "kept": "MSC Aurora", "ignored": "MSC Lena"} in body["conflicts"]


# A document may still fill a vessel or ETA the shipment does not have yet.
def test_document_fills_a_blank_vessel_and_eta(as_user, db):
    update, shipment = seed_update(db, event_type=EventType.document_received, extracted={"vessel": "MSC Lena", "new_eta": "2026-11-15"})
    as_user("user_a").post(f"/api/updates/{update.id}/decision", json={"decision": "accept"})
    db.refresh(shipment)
    assert (shipment.vessel, shipment.current_eta) == ("MSC Lena", date(2026, 11, 15))


# An older change accepted after a newer one cannot undo it: the newer ETA stays, the clash is reported.
def test_older_change_accepted_late_does_not_undo_a_newer_one(as_user, db):
    client = as_user("user_a")
    rolled, shipment = seed_update_at(db, NOV_2, event_type=EventType.vessel_change, extracted={"vessel": "MSC Aurora", "new_eta": "2026-11-24"})
    delay, _ = seed_update_at(db, NOV_27, shipment=shipment, event_type=EventType.eta_change, extracted={"new_eta": "2026-11-27"})
    client.post(f"/api/updates/{delay.id}/decision", json={"decision": "accept"})
    body = client.post(f"/api/updates/{rolled.id}/decision", json={"decision": "accept"}).json()
    db.refresh(shipment)
    assert shipment.current_eta == date(2026, 11, 27)
    assert shipment.vessel == "MSC Aurora"  # the vessel was blank, so it is filled
    assert {"field": "current_eta", "kept": "2026-11-27", "ignored": "2026-11-24"} in body["conflicts"]


# A newer change still replaces an older one.
def test_newer_change_replaces_an_older_one(as_user, db):
    client = as_user("user_a")
    rolled, shipment = seed_update_at(db, NOV_2, event_type=EventType.vessel_change, extracted={"vessel": "MSC Aurora", "new_eta": "2026-11-24"})
    client.post(f"/api/updates/{rolled.id}/decision", json={"decision": "accept"})
    delay, _ = seed_update_at(db, NOV_27, shipment=shipment, event_type=EventType.eta_change, extracted={"new_eta": "2026-11-27"})
    body = client.post(f"/api/updates/{delay.id}/decision", json={"decision": "accept"}).json()
    db.refresh(shipment)
    assert shipment.current_eta == date(2026, 11, 27)
    assert body["applied"] == {"current_eta": "2026-11-27"}


# Status follows the same rule: an older customs hold accepted after a newer clearance does not re-hold it.
def test_older_customs_hold_does_not_undo_a_newer_clearance(as_user, db):
    client = as_user("user_a")
    hold, shipment = seed_update_at(db, NOV_27, event_type=EventType.customs_hold, extracted={})
    cleared, _ = seed_update_at(db, NOV_28, shipment=shipment, event_type=EventType.customs_cleared, extracted={})
    client.post(f"/api/updates/{cleared.id}/decision", json={"decision": "accept"})
    client.post(f"/api/updates/{hold.id}/decision", json={"decision": "accept"})
    db.refresh(shipment)
    assert shipment.status == ShipmentStatus.cleared
