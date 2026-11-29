"""GET /api/tasks/needs-you and POST /api/tasks/{id}/done: escalated tasks the user must act on."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.main import app
from app.models import Alert, AlertKind, EventType, Shipment, Task, TaskStatus, TimelineEvent
from app.tasks.routes import get_now
from tests.test_memory_service import NOW, seed_task


@pytest.fixture
def as_user(db):
    """Requests as the given Clerk user on the rolled-back session, at a fixed time."""
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[get_now] = lambda: NOW

    # Switch the signed-in user for subsequent requests.
    def sign_in(user_id: str) -> TestClient:
        app.dependency_overrides[require_user] = lambda: user_id
        return TestClient(app)

    yield sign_in
    app.dependency_overrides.clear()


# An escalated task with the alert that says why.
def escalated(db, *, user_id="user_a", po_number="PO-1042", why="automatic follow-up is off", **fields) -> Task:
    task = seed_task(db, user_id=user_id, po_number=po_number, status=TaskStatus.escalated, **fields)
    db.add(Alert(user_id=user_id, kind=AlertKind.escalated, shipment_id=task.shipment_id, task_id=task.id, text=why))
    db.commit()
    return task


# ---------- GET /api/tasks/needs-you ----------


# Only the caller's escalated tasks are listed, oldest due first, with the PO, the reason and a link.
def test_needs_you_lists_own_escalated_tasks_oldest_due_first(as_user, db):
    later = escalated(db, po_number="PO-2", description="Booking confirmation", due_at=NOW - timedelta(hours=1))
    sooner = escalated(db, po_number="PO-1", description="Commercial invoice", due_at=NOW - timedelta(days=3))
    escalated(db, user_id="user_b", po_number="PO-9")
    seed_task(db, po_number="PO-3", status=TaskStatus.overdue)
    seed_task(db, po_number="PO-4", status=TaskStatus.done)

    body = as_user("user_a").get("/api/tasks/needs-you").json()
    assert [t["task_id"] for t in body] == [sooner.id, later.id]
    first = body[0]
    assert (first["po_number"], first["description"], first["reason"]) == ("PO-1", "Commercial invoice", "automatic follow-up is off")
    assert first["shipment_id"] == sooner.shipment_id
    assert first["link"] == f"/dashboard/shipments/{sooner.shipment_id}"


# The reason is the newest escalation alert for that task; reminder alerts and other tasks' alerts are ignored.
def test_needs_you_reason_is_the_newest_escalation(as_user, db):
    task = escalated(db, why="nobody is assigned to it")
    db.add_all(
        [
            Alert(user_id="user_a", kind=AlertKind.escalated, shipment_id=task.shipment_id, task_id=task.id, text="Resend refused it"),
            Alert(user_id="user_a", kind=AlertKind.reminder_sent, shipment_id=task.shipment_id, task_id=task.id, text="Sent a reminder"),
        ]
    )
    db.commit()
    [item] = as_user("user_a").get("/api/tasks/needs-you").json()
    assert item["reason"] == "Resend refused it"


# A task escalated without an alert (set by hand, say) is still listed, with no reason.
def test_needs_you_without_alert_has_no_reason(as_user, db):
    task = seed_task(db, status=TaskStatus.escalated)
    [item] = as_user("user_a").get("/api/tasks/needs-you").json()
    assert (item["task_id"], item["reason"]) == (task.id, None)


# Without a session token the list is refused.
def test_needs_you_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/tasks/needs-you").status_code == 401


# ---------- POST /api/tasks/{id}/done ----------


# Marking a task done closes it, drops it from the list, and records who closed it on the timeline.
def test_mark_done_closes_task_and_records_it(as_user, db):
    task = escalated(db, description="Booking confirmation")
    client = as_user("user_a")
    response = client.post(f"/api/tasks/{task.id}/done")
    assert response.status_code == 200
    assert response.json() == {"task_id": task.id, "status": "done"}

    db.refresh(task)
    assert task.status is TaskStatus.done
    assert client.get("/api/tasks/needs-you").json() == []
    [event] = db.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == task.shipment_id)).all()
    assert (event.event_type, event.description, event.update_id) == (EventType.other, "Booking confirmation marked done by you", None)
    assert event.occurred_at == NOW


# Marking done bumps the shipment, so other open tabs hear about it on the live stream.
def test_mark_done_bumps_the_shipment(as_user, db):
    task = escalated(db)
    before = db.get(Shipment, task.shipment_id).updated_at
    as_user("user_a").post(f"/api/tasks/{task.id}/done")
    db.expire_all()
    assert db.get(Shipment, task.shipment_id).updated_at != before


# Waiting and overdue tasks can be marked done too: the user may have handled them another way.
@pytest.mark.parametrize("status", [TaskStatus.waiting, TaskStatus.overdue])
def test_mark_done_accepts_other_open_tasks(as_user, db, status):
    task = seed_task(db, status=status)
    assert as_user("user_a").post(f"/api/tasks/{task.id}/done").status_code == 200


# Another user's task is not found, and stays as it was.
def test_mark_done_on_another_users_task_returns_404(as_user, db):
    task = escalated(db, user_id="user_b", po_number="PO-9")
    assert as_user("user_a").post(f"/api/tasks/{task.id}/done").status_code == 404
    db.refresh(task)
    assert task.status is TaskStatus.escalated


# An unknown task is not found.
def test_mark_done_on_unknown_task_returns_404(as_user):
    assert as_user("user_a").post("/api/tasks/999999/done").status_code == 404


# A task already done is a conflict, and no second timeline event is written.
def test_mark_done_twice_returns_409(as_user, db):
    task = escalated(db)
    client = as_user("user_a")
    assert client.post(f"/api/tasks/{task.id}/done").status_code == 200
    assert client.post(f"/api/tasks/{task.id}/done").status_code == 409
    assert len(db.exec(select(TimelineEvent).where(TimelineEvent.shipment_id == task.shipment_id)).all()) == 1


# Without a session token nothing is changed.
def test_mark_done_without_token_returns_401(monkeypatch, db):
    task = escalated(db)
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    app.dependency_overrides[get_session] = lambda: db
    try:
        assert TestClient(app).post(f"/api/tasks/{task.id}/done").status_code == 401
    finally:
        app.dependency_overrides.clear()
    db.refresh(task)
    assert task.status is TaskStatus.escalated
