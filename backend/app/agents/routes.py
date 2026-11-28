"""The memory agent over HTTP: run it by hand (for the demo), and the alert shape the live stream sends."""

import logging
from datetime import UTC, datetime
from functools import lru_cache
from typing import Optional

import anthropic
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session

from app.agents.mailer import Mailer, ResendMailer
from app.agents.memory import check_overdue_tasks
from app.agents.templates import ClaudeOpeningPolisher, OpeningPolisher, PlainOpeningPolisher
from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.models import Alert, AlertKind

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/memory", tags=["memory"])


class AlertOut(BaseModel):
    id: int
    kind: AlertKind
    text: str
    shipment_id: int
    task_id: Optional[int]
    message_id: Optional[int]  # the logged reminder email, for reminder_sent
    link: str  # where the frontend sends the user: the shipment page with its tasks
    created_at: datetime


class MemoryRunOut(BaseModel):
    marked_overdue: int
    sent: int
    escalated: int
    waiting: int
    failed: int
    channel_reminders: int


# The alert as the live stream sends it.
def alert_out(alert: Alert) -> AlertOut:
    return AlertOut(
        id=alert.id,
        kind=alert.kind,
        text=alert.text,
        shipment_id=alert.shipment_id,
        task_id=alert.task_id,
        message_id=alert.message_id,
        link=f"/dashboard/shipments/{alert.shipment_id}",
        created_at=alert.created_at,
    )


# One Resend client per key and sender, reused across runs.
@lru_cache
def _resend(api_key: str, sender: str) -> ResendMailer:
    return ResendMailer(api_key, sender=sender)


# The Resend mailer, or None without a key: reminders are then not sent (and not logged as sent).
def get_mailer() -> Optional[Mailer]:
    if not settings.resend_api_key:
        logger.warning("memory_mailer_not_configured: set RESEND_API_KEY")
        return None
    return _resend(settings.resend_api_key, settings.resend_from)


# One Anthropic client per key.
@lru_cache
def _anthropic_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


# Claude-written greetings, or the plain greeting without an API key; overridden in tests.
def get_polisher() -> OpeningPolisher:
    if not settings.anthropic_api_key:
        return PlainOpeningPolisher()
    return ClaudeOpeningPolisher(_anthropic_client(settings.anthropic_api_key))


# The current time; overridden in tests.
def get_now() -> datetime:
    return datetime.now(UTC)


# Run the memory agent now, for the caller's shipments only (the scheduler covers everyone).
@router.post("/run", response_model=MemoryRunOut)
def run(
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    mailer: Optional[Mailer] = Depends(get_mailer),
    polisher: OpeningPolisher = Depends(get_polisher),
    now: datetime = Depends(get_now),
) -> MemoryRunOut:
    result = check_overdue_tasks(session, mailer=mailer, polisher=polisher, now=now, owner_user_id=user_id)
    logger.info("memory_run_manual user_id=%s sent=%d escalated=%d", user_id, result.sent, result.escalated)
    return MemoryRunOut(
        marked_overdue=result.marked_overdue,
        sent=result.sent,
        escalated=result.escalated,
        waiting=result.waiting,
        failed=result.failed,
        channel_reminders=result.channel_reminders,
    )
