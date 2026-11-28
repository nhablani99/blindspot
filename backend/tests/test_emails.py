"""GET /api/emails/{id}: the source email behind a notification, for its owner only."""

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.models import Attachment
from tests.test_notifications import as_user, seed_update  # noqa: F401  (as_user is a fixture)


# The owner sees the email's headers, body and attachment names (not the file bytes).
def test_owner_reads_the_source_email(as_user, db):  # noqa: F811
    update, _ = seed_update(db)
    db.add(Attachment(email_id=update.email_id, filename="arrival-notice.pdf", content=b"%PDF-1.4"))
    db.flush()
    response = as_user("user_a").get(f"/api/emails/{update.email_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == update.email_id
    assert body["from_address"] == "ops@harbor-forwarding.example"
    assert body["subject"] == "PO-1042 update"
    assert "PO-1042" in body["body"]
    assert body["attachments"] == ["arrival-notice.pdf"]


# Someone else's email, or one that does not exist, is a 404.
def test_someone_elses_email_returns_404(as_user, db):  # noqa: F811
    update, _ = seed_update(db, user_id="user_b")
    client = as_user("user_a")
    assert client.get(f"/api/emails/{update.email_id}").status_code == 404
    assert client.get("/api/emails/999999").status_code == 404


# Without a session token nothing is shown.
def test_email_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/emails/1").status_code == 401
