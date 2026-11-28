"""GET /api/me through the real app. Token checking itself is covered in test_auth.py."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

ORIGIN = "http://localhost:3000"
client = TestClient(app)


@pytest.fixture(scope="module")
def signing_key():
    """An RSA key pair standing in for Clerk's instance key."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def clerk_settings(monkeypatch, signing_key):
    """Verify tokens against our public key; without any key require_user answers 500 by design."""
    public_pem = signing_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    monkeypatch.setattr(settings, "clerk_jwt_key", public_pem)
    monkeypatch.setattr(settings, "cors_origins", ORIGIN)


# 8. Without a bearer token the endpoint must refuse the request.
def test_me_without_token_returns_401():
    response = client.get("/api/me")
    assert response.status_code == 401


# 9. With a valid session token it returns that user's id.
def test_me_with_valid_token_returns_user_id(signing_key):
    now = int(time.time())
    claims = {"sub": "user_123", "sid": "sess_1", "azp": ORIGIN, "iat": now, "nbf": now - 5, "exp": now + 60}
    token = jwt.encode(claims, signing_key, algorithm="RS256")
    response = client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json() == {"user_id": "user_123"}
