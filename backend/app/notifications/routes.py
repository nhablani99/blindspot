"""Notifications: the signed-in user's pending updates, reviewed with accept or reject."""

import logging
from collections import OrderedDict
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select

from app.auth import require_user
from app.config import settings
from app.db import get_session
from app.models import Email, EventType, IntakeConversation, PurchaseOrder, ReviewStatus, Shipment, TimelineEvent, Update
from app.notifications.review import CHANGE_EVENTS, apply_update
from app.notifications.speech import ElevenLabsSpeaker, Speaker, SpeechError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

CHECK_CLOSELY_BELOW = 0.7  # confidence under this asks for a closer look, as does any fuzzy link


class SourceEmail(BaseModel):
    subject: str
    from_address: str
    received_at: datetime
    folder: str


class Notification(BaseModel):
    id: int
    event_type: EventType
    summary: str
    confidence: float
    created_at: datetime
    po_number: str
    shipment_id: int
    conversation_id: Optional[int]
    extracted: dict[str, Any]
    email: SourceEmail
    link_method: Optional[str]
    link_confidence: Optional[float]
    check_closely: bool


class PendingCount(BaseModel):
    pending: int


# Pending updates on shipments the user owns, joined to their email, shipment and PO.
def _pending(user_id: str):
    return (
        select(Update, Email, PurchaseOrder)
        .join(Email, Email.id == Update.email_id)
        .join(Shipment, Shipment.id == Update.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(PurchaseOrder.user_id == user_id, Update.status == ReviewStatus.pending)
    )


# The user's pending updates, newest first.
@router.get("", response_model=list[Notification])
def list_notifications(user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> list[Notification]:
    rows = session.exec(_pending(user_id).order_by(Update.created_at.desc(), Update.id.desc())).all()
    shipment_ids = {u.shipment_id for u, _, _ in rows}
    conversations = (
        dict(
            session.exec(
                select(IntakeConversation.shipment_id, IntakeConversation.id).where(
                    IntakeConversation.user_id == user_id, IntakeConversation.shipment_id.in_(shipment_ids)
                )
            ).all()
        )
        if shipment_ids
        else {}
    )
    return [
        Notification(
            id=u.id,
            event_type=u.event_type,
            summary=u.summary,
            confidence=u.confidence,
            created_at=u.created_at,
            po_number=po.po_number,
            shipment_id=u.shipment_id,
            conversation_id=conversations.get(u.shipment_id),
            extracted=u.extracted,
            email=SourceEmail(subject=e.subject, from_address=e.from_address, received_at=e.received_at, folder=e.folder),
            link_method=e.link_method,
            link_confidence=e.link_confidence,
            check_closely=e.link_method != "exact" or u.confidence < CHECK_CLOSELY_BELOW,
        )
        for u, e, po in rows
    ]


# How many updates wait for review, for the nav badge.
@router.get("/count", response_model=PendingCount)
def count_notifications(user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> PendingCount:
    subquery = _pending(user_id).subquery()
    return PendingCount(pending=session.exec(select(func.count()).select_from(subquery)).one())


class ReviewResult(BaseModel):
    id: int
    status: Literal["accepted", "rejected"]
    applied: dict[str, str]  # field -> new value on the shipment
    conflicts: list[dict[str, str]]  # existing IDs that were kept: {field, kept, ignored}


# The user's update and its email and shipment; 404 when missing or someone else's, 409 when already reviewed.
def _reviewable(session: Session, user_id: str, update_id: int) -> tuple[Update, Email, Shipment]:
    row = session.exec(
        select(Update, Email, Shipment)
        .join(Email, Email.id == Update.email_id)
        .join(Shipment, Shipment.id == Update.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(Update.id == update_id, PurchaseOrder.user_id == user_id)
        .with_for_update(of=Update)  # two clicks at once cannot both review it
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    if row[0].status != ReviewStatus.pending:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This update was already {row[0].status.value}")
    return row


# Accept: apply the update to its shipment and record it on the timeline, in one transaction.
@router.post("/{update_id}/accept", response_model=ReviewResult)
def accept(update_id: int, user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> ReviewResult:
    update, email, shipment = _reviewable(session, user_id, update_id)
    # The newest change already accepted for this shipment; an older one may not undo it.
    last_change = session.exec(
        select(func.max(TimelineEvent.occurred_at)).where(
            TimelineEvent.shipment_id == shipment.id, TimelineEvent.event_type.in_(CHANGE_EVENTS)
        )
    ).one()
    authoritative = update.event_type in CHANGE_EVENTS and (last_change is None or email.received_at >= last_change)
    applied = apply_update(shipment, update.event_type, update.extracted, authoritative=authoritative)
    update.status, update.reviewed_at = ReviewStatus.accepted, datetime.now(UTC)
    session.add_all(
        [
            shipment,
            update,
            TimelineEvent(
                shipment_id=shipment.id,
                update_id=update.id,
                event_type=update.event_type,
                description=update.summary,
                occurred_at=email.received_at,
            ),
        ]
    )
    session.commit()
    logger.info(
        "update_accepted user_id=%s update_id=%s shipment_id=%s applied=%s conflicts=%d",
        user_id, update.id, shipment.id, sorted(applied.changes), len(applied.conflicts),
    )
    return ReviewResult(id=update.id, status="accepted", applied=applied.changes, conflicts=applied.conflicts)


# Reject: close the update without touching the shipment.
@router.post("/{update_id}/reject", response_model=ReviewResult)
def reject(update_id: int, user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> ReviewResult:
    update, _, _ = _reviewable(session, user_id, update_id)
    update.status, update.reviewed_at = ReviewStatus.rejected, datetime.now(UTC)
    session.add(update)
    session.commit()
    logger.info("update_rejected user_id=%s update_id=%s", user_id, update.id)
    return ReviewResult(id=update.id, status="rejected", applied={}, conflicts=[])


# ---------- Read aloud ----------


class SpeechCache:
    """Recent audio by (update, summary), so replaying a notification is not charged again."""

    def __init__(self, size: int = 64):
        self._items: OrderedDict[tuple[int, str], bytes] = OrderedDict()
        self._size = size

    # Cached audio for this update's summary, or None.
    def get(self, key: tuple[int, str]) -> bytes | None:
        if key in self._items:
            self._items.move_to_end(key)
            return self._items[key]
        return None

    # Remember audio, dropping the least recently played past the size limit.
    def put(self, key: tuple[int, str], audio: bytes) -> None:
        self._items[key] = audio
        self._items.move_to_end(key)
        while len(self._items) > self._size:
            self._items.popitem(last=False)


_speech_cache = SpeechCache()


# The process-wide audio cache; overridden in tests.
def get_speech_cache() -> SpeechCache:
    return _speech_cache


# One ElevenLabs client per key and voice.
@lru_cache
def _elevenlabs(api_key: str, voice_id: str, model_id: str) -> ElevenLabsSpeaker:
    return ElevenLabsSpeaker(api_key, voice_id=voice_id, model_id=model_id)


# The ElevenLabs speaker, or a 503 when no key is configured; overridden in tests.
def get_speaker() -> Speaker:
    if not settings.elevenlabs_api_key:
        logger.error("speech_not_configured: set ELEVENLABS_API_KEY")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Read aloud is not configured on the server")
    return _elevenlabs(settings.elevenlabs_api_key, settings.elevenlabs_voice_id, settings.elevenlabs_model_id)


# MP3 of the notification's stored summary. The text never comes from the browser, so this route
# cannot be used as a general text-to-speech service on the account's ElevenLabs quota.
@router.post("/{update_id}/speech", response_class=Response)
def speech(
    update_id: int,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    speaker: Speaker = Depends(get_speaker),
    cache: SpeechCache = Depends(get_speech_cache),
) -> Response:
    update = session.exec(
        select(Update)
        .join(Shipment, Shipment.id == Update.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(Update.id == update_id, PurchaseOrder.user_id == user_id)
    ).first()
    if update is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    key = (update.id, update.summary)
    audio = cache.get(key)
    if audio is None:
        try:
            audio = speaker(update.summary)
        except SpeechError as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
        cache.put(key, audio)
    return Response(content=audio, media_type="audio/mpeg")
