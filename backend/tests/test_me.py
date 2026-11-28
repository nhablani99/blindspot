import os

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app

CLERK_API = "https://api.clerk.com/v1"
client = TestClient(app)


# Header for calls to Clerk's admin API.
def _clerk_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {os.environ['CLERK_SECRET_KEY']}"}


@pytest.fixture
def clerk_session_token():
    """Mint a real session JWT for the e2e test user, then revoke the session."""
    if not os.environ.get("CLERK_SECRET_KEY") or not os.environ.get("E2E_CLERK_USER_USERNAME"):
        pytest.skip("CLERK_SECRET_KEY / E2E_CLERK_USER_USERNAME not set in backend/.env")

    with httpx.Client(base_url=CLERK_API, headers=_clerk_headers(), timeout=15) as clerk:
        users = clerk.get("/users", params={"email_address": os.environ["E2E_CLERK_USER_USERNAME"]})
        users.raise_for_status()
        assert users.json(), "e2e test user not found in Clerk"
        user_id = users.json()[0]["id"]

        session = clerk.post("/sessions", json={"user_id": user_id})
        session.raise_for_status()
        session_id = session.json()["id"]
        token = clerk.post(f"/sessions/{session_id}/tokens", json={})
        token.raise_for_status()
        try:
            yield user_id, token.json()["jwt"]
        finally:
            clerk.post(f"/sessions/{session_id}/revoke", json={})


# 8. Without a bearer token the endpoint must refuse the request.
def test_me_without_token_returns_401():
    response = client.get("/api/me")
    assert response.status_code == 401


# 9. With a valid Clerk session token it returns that user's id.
def test_me_with_valid_token_returns_user_id(clerk_session_token):
    user_id, jwt = clerk_session_token
    response = client.get("/api/me", headers={"Authorization": f"Bearer {jwt}"})
    assert response.status_code == 200
    body = response.json()
    assert user_id in (body.get("user_id"), body.get("id"))
