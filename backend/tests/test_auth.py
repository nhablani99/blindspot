"""The Clerk auth dependency, checked with locally signed tokens (no network)."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth import require_user
from app.config import settings

ORIGIN = "http://localhost:3000"

# A throwaway app so the dependency is tested through real HTTP requests.
_app = FastAPI()


# Echo the authenticated user id.
@_app.get("/whoami")
def whoami(user_id: str = Depends(require_user)) -> dict[str, str]:
    return {"user_id": user_id}


client = TestClient(_app)


@pytest.fixture(scope="module")
def signing_key():
    """An RSA key pair standing in for Clerk's instance key."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def clerk_settings(monkeypatch, signing_key):
    """Point the dependency at our public key, as CLERK_JWT_KEY would in production."""
    public_pem = signing_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    monkeypatch.setattr(settings, "clerk_jwt_key", public_pem)
    monkeypatch.setattr(settings, "cors_origins", ORIGIN)


# Sign a session token shaped like Clerk's, with overridable claims.
def session_token(signing_key, **overrides):
    now = int(time.time())
    claims = {"sub": "user_123", "sid": "sess_1", "azp": ORIGIN, "iat": now, "nbf": now - 5, "exp": now + 60}
    claims.update(overrides)
    return jwt.encode(claims, signing_key, algorithm="RS256")


# Without a token the request is refused.
def test_missing_token_returns_401():
    assert client.get("/whoami").status_code == 401


# A token that is not a JWT is refused.
def test_garbage_token_returns_401():
    response = client.get("/whoami", headers={"Authorization": "Bearer not-a-jwt"})
    assert response.status_code == 401


# A valid session token yields its user id.
def test_valid_token_returns_user_id(signing_key):
    token = session_token(signing_key)
    response = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json() == {"user_id": "user_123"}


# An expired token is refused.
def test_expired_token_returns_401(signing_key):
    token = session_token(signing_key, iat=int(time.time()) - 600, exp=int(time.time()) - 300)
    response = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


# A token minted for another site (wrong authorized party) is refused.
def test_token_for_another_origin_returns_401(signing_key):
    token = session_token(signing_key, azp="https://evil.example")
    response = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


# A token signed by someone else's key is refused.
def test_token_signed_by_another_key_returns_401():
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = session_token(other)
    response = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


# With no Clerk keys configured the server fails loudly instead of letting anyone in.
def test_unconfigured_auth_returns_500(monkeypatch, signing_key):
    monkeypatch.setattr(settings, "clerk_secret_key", None)
    monkeypatch.setattr(settings, "clerk_jwt_key", None)
    token = session_token(signing_key)
    response = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 500
