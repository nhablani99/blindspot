"""POST /api/intake/run: run the intake agent over the signed-in user's unprocessed emails."""

import logging
from functools import lru_cache
from typing import Optional

import anthropic
from fastapi import APIRouter, Depends, HTTPException, status
from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlmodel import Session

from app.assistant.embeddings import Embedder
from app.assistant.indexing import configured_embedder
from app.auth import require_user
from app.checkpoint import get_checkpointer
from app.config import settings
from app.db import get_session
from app.intake.extract import ClaudeUpdateExtractor, UpdateExtractor
from app.intake.graph import run_intake
from app.intake.pdf import ClaudePdfReader, PdfReader
from app.intake.schemas import IntakeRunResult

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/intake", tags=["intake"])


# One Anthropic client per key, shared by both Claude-backed readers.
@lru_cache
def _client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


# The configured key, or a 503 that says so (the SDK would otherwise fail obscurely or use stray credentials).
def _api_key() -> str:
    if not settings.anthropic_api_key:
        logger.error("intake_not_configured: set ANTHROPIC_API_KEY")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Reading emails is not configured on the server")
    return settings.anthropic_api_key


# Claude-backed update extraction; overridden in tests.
def get_update_extractor() -> UpdateExtractor:
    return ClaudeUpdateExtractor(_client(_api_key()))


# Claude-backed PDF reading for scans; overridden in tests.
def get_pdf_reader() -> PdfReader:
    return ClaudePdfReader(_client(_api_key()))


# Voyage embeddings for semantic email search, or None without a key; overridden in tests.
def get_embedder() -> Optional[Embedder]:
    return configured_embedder()


# Process every unprocessed email in the user's inbox and report what happened.
@router.post("/run", response_model=IntakeRunResult)
def run(
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    extractor: UpdateExtractor = Depends(get_update_extractor),
    pdf_reader: PdfReader = Depends(get_pdf_reader),
    checkpointer: BaseCheckpointSaver = Depends(get_checkpointer),
    embedder: Optional[Embedder] = Depends(get_embedder),
) -> IntakeRunResult:
    result = run_intake(session, user_id, extractor=extractor, pdf_reader=pdf_reader, checkpointer=checkpointer, embedder=embedder)
    logger.info("intake_run user_id=%s %s", user_id, result.model_dump())
    return result
