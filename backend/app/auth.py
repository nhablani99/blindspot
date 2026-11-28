"""Clerk session verification for FastAPI routes."""

import logging

from clerk_backend_api.security import authenticate_request
from clerk_backend_api.security.types import AuthenticateRequestOptions
from fastapi import HTTPException, Request, status

from app.config import settings

logger = logging.getLogger(__name__)


# Verify the request's Clerk session token and return the Clerk user id, or raise 401.
def require_user(request: Request) -> str:
    if not settings.clerk_secret_key and not settings.clerk_jwt_key:
        # A deploy missing its keys must not quietly reject (or admit) everyone.
        logger.error("auth_not_configured: set CLERK_SECRET_KEY or CLERK_JWT_KEY")
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Authentication is not configured")

    state = authenticate_request(
        request,
        AuthenticateRequestOptions(
            secret_key=settings.clerk_secret_key,
            jwt_key=settings.clerk_jwt_key,
            authorized_parties=settings.cors_origin_list,
            # API keys and machine tokens are not users.
            accepts_token=["session_token"],
        ),
    )
    if not state.is_signed_in or not state.payload or not state.payload.get("sub"):
        logger.info("auth_rejected path=%s reason=%s", request.url.path, state.reason and state.reason.value[0])
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in", headers={"WWW-Authenticate": "Bearer"})
    return state.payload["sub"]
