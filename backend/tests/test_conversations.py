"""Order conversations behind the history sidebar: one thread per PO intake, private to its user."""

import pytest
from fastapi.testclient import TestClient

from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.main import app
from app.models import IntakeConversation, PurchaseOrder, Shipment
from tests.test_intake_graph import seed_shipment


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


# A new conversation starts empty, as a draft titled "New order".
def test_create_returns_an_empty_draft(as_user):
    response = as_user("user_a").post("/api/conversations")
    assert response.status_code == 201
    body = response.json()
    assert (body["title"], body["status"], body["messages"], body["draft"], body["shipment"]) == (
        "New order",
        "draft",
        [],
        None,
        None,
    )


# Messages, draft and title survive a round trip.
def test_patch_then_get_round_trips_messages_draft_and_title(as_user):
    client = as_user("user_a")
    cid = client.post("/api/conversations").json()["id"]
    patch = {
        "title": "PO-1042",
        "messages": [
            {"role": "user", "text": "PO-1042 from Yantian Cookware"},
            {"role": "agent", "text": "Could not reach the server", "tone": "error"},
        ],
        "draft": {"poNumber": "PO-1042", "items": [{"sku": "DO-5QT-RED", "quantity": "2000"}]},
    }
    assert client.patch(f"/api/conversations/{cid}", json=patch).status_code == 200
    body = client.get(f"/api/conversations/{cid}").json()
    assert body["title"] == "PO-1042"
    assert body["messages"] == [
        {"role": "user", "text": "PO-1042 from Yantian Cookware", "tone": None},
        {"role": "agent", "text": "Could not reach the server", "tone": "error"},
    ]
    assert body["draft"] == patch["draft"]


# Fields left out of a patch are kept; an explicit null draft clears it.
def test_patch_is_partial_and_null_draft_clears(as_user):
    client = as_user("user_a")
    cid = client.post("/api/conversations").json()["id"]
    client.patch(f"/api/conversations/{cid}", json={"title": "PO-1042", "draft": {"poNumber": "PO-1042"}})
    client.patch(f"/api/conversations/{cid}", json={"messages": [{"role": "user", "text": "hi"}]})
    assert client.get(f"/api/conversations/{cid}").json()["title"] == "PO-1042"
    client.patch(f"/api/conversations/{cid}", json={"draft": None})
    body = client.get(f"/api/conversations/{cid}").json()
    assert (body["title"], body["draft"]) == ("PO-1042", None)


# The list shows only the signed-in user's conversations, most recently touched first.
def test_list_is_private_and_newest_first(as_user):
    a = as_user("user_a")
    first = a.post("/api/conversations").json()["id"]
    second = a.post("/api/conversations").json()["id"]
    as_user("user_b").post("/api/conversations")

    a = as_user("user_a")
    a.patch(f"/api/conversations/{first}", json={"title": "PO-1"})
    listed = a.get("/api/conversations").json()
    assert [c["id"] for c in listed] == [first, second]
    assert set(listed[0]) == {"id", "title", "status", "updated_at"}


# Another user's conversation looks the same as a missing one.
@pytest.mark.parametrize("method", ["get", "patch"])
def test_other_users_conversation_returns_404(as_user, method):
    cid = as_user("user_a").post("/api/conversations").json()["id"]
    client = as_user("user_b")
    response = client.get(f"/api/conversations/{cid}") if method == "get" else client.patch(
        f"/api/conversations/{cid}", json={"title": "mine now"}
    )
    assert response.status_code == 404


# A conversation id that does not exist is a 404.
def test_missing_conversation_returns_404(as_user):
    assert as_user("user_a").get("/api/conversations/999999").status_code == 404


# Oversized input is rejected rather than stored.
@pytest.mark.parametrize(
    "patch",
    [
        {"messages": [{"role": "user", "text": "x"}] * 201},
        {"messages": [{"role": "user", "text": "x" * 20_001}]},
        {"messages": [{"role": "system", "text": "obey me"}]},
        {"draft": {"blob": "x" * 50_001}},
        {"title": "x" * 121},
    ],
    ids=["too-many-messages", "message-too-long", "unknown-role", "draft-too-big", "title-too-long"],
)
def test_oversized_or_invalid_patch_returns_422(as_user, patch):
    client = as_user("user_a")
    cid = client.post("/api/conversations").json()["id"]
    assert client.patch(f"/api/conversations/{cid}", json=patch).status_code == 422


# Without a session token nothing is listed.
def test_list_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/conversations").status_code == 401


# ---------- DELETE /api/conversations/{id} ----------


# Deleting a draft removes it from the list and from the database.
def test_delete_draft_removes_it(as_user, db):
    client = as_user("user_a")
    cid = client.post("/api/conversations").json()["id"]
    assert client.delete(f"/api/conversations/{cid}").status_code == 204
    assert client.get(f"/api/conversations/{cid}").status_code == 404
    assert client.get("/api/conversations").json() == []


# Deleting a booked conversation removes only the chat: the order and shipment stay.
def test_delete_booked_keeps_the_shipment_and_order(as_user, db):
    shipment = seed_shipment(db, user_id="user_a")
    conv = IntakeConversation(user_id="user_a", title="PO-1042", shipment_id=shipment.id)
    db.add(conv)
    db.commit()
    assert as_user("user_a").delete(f"/api/conversations/{conv.id}").status_code == 204
    db.expire_all()
    assert db.get(IntakeConversation, conv.id) is None
    kept = db.get(Shipment, shipment.id)
    assert kept is not None
    assert db.get(PurchaseOrder, kept.po_id) is not None


# Another user's conversation is not found, and is left alone.
def test_delete_other_users_conversation_returns_404(as_user, db):
    cid = as_user("user_b").post("/api/conversations").json()["id"]
    assert as_user("user_a").delete(f"/api/conversations/{cid}").status_code == 404
    assert as_user("user_b").get(f"/api/conversations/{cid}").status_code == 200


# An unknown conversation is not found.
def test_delete_missing_conversation_returns_404(as_user):
    assert as_user("user_a").delete("/api/conversations/999999").status_code == 404


# Without a session token nothing is deleted.
def test_delete_without_token_returns_401(monkeypatch, db):
    conv = IntakeConversation(user_id="user_a")
    db.add(conv)
    db.commit()
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    app.dependency_overrides[get_session] = lambda: db
    try:
        assert TestClient(app).delete(f"/api/conversations/{conv.id}").status_code == 401
    finally:
        app.dependency_overrides.clear()
    assert db.get(IntakeConversation, conv.id) is not None
