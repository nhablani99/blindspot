"""POST /api/memory/run, and the scheduler that runs the same job every 5 minutes."""

from datetime import timedelta

import pytest
from apscheduler.triggers.interval import IntervalTrigger
from fastapi.testclient import TestClient

from app.agents.routes import get_mailer, get_now, get_polisher
from app.agents.scheduler import JOB_ID, build_scheduler
from app.agents.templates import PlainOpeningPolisher
from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.main import app
from tests.test_memory_service import NOW, StubMailer, seed_task


@pytest.fixture
def client_as(db):
    """Requests as a given user on the rolled-back session, with Resend and Claude stubbed."""
    mailer = StubMailer()
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[get_mailer] = lambda: mailer
    app.dependency_overrides[get_polisher] = PlainOpeningPolisher
    app.dependency_overrides[get_now] = lambda: NOW

    # Switch the signed-in user.
    def sign_in(user_id: str) -> TestClient:
        app.dependency_overrides[require_user] = lambda: user_id
        return TestClient(app)

    sign_in.mailer = mailer
    yield sign_in
    app.dependency_overrides.clear()


# Without a session token the run is refused.
def test_run_requires_sign_in(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_dummy")
    assert TestClient(app).post("/api/memory/run").status_code == 401


# The run reports what it did, for the caller's shipments only.
def test_run_reports_counts_for_the_callers_shipments(client_as, db):
    seed_task(db, user_id="user_a", po_number="PO-A")
    seed_task(db, user_id="user_a", po_number="PO-A2", auto_followup=False)
    seed_task(db, user_id="user_b", po_number="PO-B")
    response = client_as("user_a").post("/api/memory/run")
    assert response.status_code == 200
    assert response.json() == {"marked_overdue": 2, "sent": 1, "escalated": 1, "waiting": 0, "failed": 0, "channel_reminders": 0}
    assert [e["to"] for e in client_as.mailer.sent] == ["PO-A@yantian.example"]


# Running again right away sends nothing more.
def test_running_twice_sends_once(client_as, db):
    seed_task(db)
    client = client_as("user_a")
    client.post("/api/memory/run")
    assert client.post("/api/memory/run").json()["waiting"] == 1
    assert len(client_as.mailer.sent) == 1


# The scheduler runs the job every 5 minutes, never two at once, without queueing missed runs.
def test_scheduler_runs_every_5_minutes_one_at_a_time():
    calls = []
    scheduler = build_scheduler(lambda: calls.append(1))
    job = scheduler.get_job(JOB_ID)
    assert isinstance(job.trigger, IntervalTrigger)
    assert job.trigger.interval == timedelta(minutes=5)
    assert (job.max_instances, job.coalesce) == (1, True)
    job.func()
    assert calls == [1]
    assert not scheduler.running  # built, not started: lifespan starts it
