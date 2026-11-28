"""GET /api/me through the real app. Token checking itself is covered in test_auth.py."""

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def clerk_settings(monkeypatch):
    """Configure auth with a placeholder key; without any key require_user answers 500 by design."""
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    monkeypatch.setattr(settings, "clerk_jwt_key", None)
    monkeypatch.setattr(settings, "cors_origins", "http://localhost:3000")


# 8. Without a bearer token the endpoint must refuse the request.
def test_me_without_token_returns_401():
    response = client.get("/api/me")
    assert response.status_code == 401
