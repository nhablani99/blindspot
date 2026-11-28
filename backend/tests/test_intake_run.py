"""POST /api/intake/run: processes the signed-in user's unprocessed emails (Claude stubbed)."""

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from app.auth import require_user
from app.checkpoint import checkpoint_serde, get_checkpointer
from app.config import settings
from app.db import get_session
from app.intake.routes import get_pdf_reader, get_update_extractor
from app.main import app
from tests.test_intake_graph import ROLLED_BODY, ROLLED_UPDATE, FakePdfReader, StubExtractor, seed_email, seed_shipment


@pytest.fixture
def client(db):
    """Signed in as user_a, on the rolled-back session, with Claude stubbed."""
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[require_user] = lambda: "user_a"
    app.dependency_overrides[get_update_extractor] = lambda: StubExtractor({"rolled": ROLLED_UPDATE})
    app.dependency_overrides[get_pdf_reader] = lambda: FakePdfReader()
    saver = InMemorySaver(serde=checkpoint_serde())
    app.dependency_overrides[get_checkpointer] = lambda: saver
    yield TestClient(app)
    app.dependency_overrides.clear()


# A run reports how many emails it processed, linked and left unlinked.
def test_run_processes_and_reports_counts(client, db):
    seed_shipment(db)
    seed_email(db, ROLLED_BODY, subject="rolled")
    seed_email(db, "Exclusive offer on shipping labels", folder="spam")
    db.commit()
    response = client.post("/api/intake/run")
    assert response.status_code == 200
    assert response.json() == {"processed": 2, "linked": 1, "unlinked": 1, "failed": 0}


# Running again finds nothing new.
def test_second_run_reports_nothing(client, db):
    seed_shipment(db)
    seed_email(db, ROLLED_BODY, subject="rolled")
    db.commit()
    client.post("/api/intake/run")
    assert client.post("/api/intake/run").json() == {"processed": 0, "linked": 0, "unlinked": 0, "failed": 0}


# With no Anthropic key the route says so instead of crashing inside the SDK.
def test_run_without_anthropic_key_returns_503(db, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[require_user] = lambda: "user_a"
    try:
        response = TestClient(app).post("/api/intake/run")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503


# Without a session token nothing runs.
def test_run_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).post("/api/intake/run").status_code == 401
