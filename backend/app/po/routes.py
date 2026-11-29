"""HTTP routes for PO intake."""

import logging
from datetime import date
from functools import lru_cache

import anthropic
from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session

from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.po.extract import ClaudePOExtractor, ExtractionError, POExtractor, drop_unsupported_ids
from app.po.schemas import ConfirmRequest, ParseRequest, ParseResponse, ShipmentOut
from app.po.service import ConfirmError, confirm_po, preview_matches

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/po", tags=["po"])


# One Claude-backed extractor per key, built once.
@lru_cache
def _claude_extractor(api_key: str) -> POExtractor:
    return ClaudePOExtractor(anthropic.Anthropic(api_key=api_key))


# The extractor for /parse; overridden in tests. 503 when no key is configured.
def get_extractor() -> POExtractor:
    # Only an explicit ANTHROPIC_API_KEY is used. Left to itself the SDK falls back to whatever
    # credentials the machine has, which either crashes inside it (a bare 500) or sends a stray token.
    if not settings.anthropic_api_key:
        logger.error("po_extract_not_configured: set ANTHROPIC_API_KEY")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Reading POs is not configured on the server")
    return _claude_extractor(settings.anthropic_api_key)


# Extract PO fields from chat text and preview supplier/product matches; saves nothing.
@router.post("/parse", response_model=ParseResponse)
def parse_po(
    body: ParseRequest,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    extractor: POExtractor = Depends(get_extractor),
) -> ParseResponse:
    try:
        parsed = extractor(body.text, today=date.today())
    except ExtractionError as e:
        logger.warning("po_parse_failed user_id=%s chars=%d error=%s", user_id, len(body.text), e)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    parsed = drop_unsupported_ids(parsed, body.text)
    logger.info("po_parsed user_id=%s items=%d has_po_number=%s", user_id, len(parsed.items), parsed.po_number is not None)
    return preview_matches(session, user_id, parsed)


# Save a confirmed PO and open its shipment; returns what the shipment card shows.
@router.post("/confirm", response_model=ShipmentOut, status_code=status.HTTP_201_CREATED)
def confirm(
    body: ConfirmRequest,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
) -> ShipmentOut:
    try:
        return confirm_po(session, user_id, body)
    except ConfirmError as e:
        logger.info("po_confirm_rejected user_id=%s status=%s field=%s", user_id, e.status_code, e.field)
        raise HTTPException(e.status_code, {"message": e.message, "field": e.field}) from e
