"""Acting on one pending update: decide it (accept / reject) or hear its summary read aloud."""

import logging
from collections import OrderedDict
from datetime import date
from functools import lru_cache
from typing import Literal

import anthropic
from fastapi import APIRouter, Depends, HTTPException, Response, status
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from pydantic import BaseModel
from sqlmodel import Session, select

from app.auth import require_user
from app.checkpoint import get_checkpointer
from app.config import settings
from app.db import get_session
from app.comms.draft import ClaudeCommsDrafter, CommsDrafter, PlainCommsDrafter
from app.comms.routing import should_notify
from app.comms.service import discard_pending_drafts, draft_department_messages
from app.impact.engine import worst_risk
from app.impact.explain import ClaudeImpactExplainer, ImpactExplainer, PlainImpactExplainer
from app.impact.service import assess_shipment, utc_today
from app.intake.graph import build_intake_graph, close_comms_reviews, thread_config
from app.models import PurchaseOrder, ReviewStatus, Shipment, Update
from app.notifications.decisions import Decision, Review, decide
from app.notifications.speech import ElevenLabsSpeaker, Speaker, SpeechError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/updates", tags=["updates"])


# The user's update, or a 404 when it is missing or someone else's.
def _owned_update(session: Session, user_id: str, update_id: int, *, lock: bool = False) -> Update:
    query = (
        select(Update)
        .join(Shipment, Shipment.id == Update.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(Update.id == update_id, PurchaseOrder.user_id == user_id)
    )
    if lock:
        query = query.with_for_update(of=Update)  # two clicks at once cannot both decide it
    update = session.exec(query).first()
    if update is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    return update


# ---------- Decision ----------


class DecisionIn(BaseModel):
    decision: Decision


class ReviewResult(BaseModel):
    id: int
    status: Literal["accepted", "rejected"]
    applied: dict[str, str]  # field -> new value on the shipment
    conflicts: list[dict[str, str]]  # values that were kept: {field, kept, ignored}


# One Anthropic client per key, reused across requests.
@lru_cache
def _anthropic_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)


# Claude-backed impact explanations, or plain-code ones without an API key: accepting must never
# fail over a missing key, since the forecast itself needs no AI. Overridden in tests.
def get_impact_explainer() -> ImpactExplainer:
    if not settings.anthropic_api_key:
        logger.warning("impact_explainer_without_api_key using=plain")
        return PlainImpactExplainer()
    return ClaudeImpactExplainer(_anthropic_client(settings.anthropic_api_key))


# Claude-drafted department messages, or the plain-code template without an API key; overridden in tests.
def get_comms_drafter() -> CommsDrafter:
    if not settings.anthropic_api_key:
        logger.warning("comms_drafter_without_api_key using=template")
        return PlainCommsDrafter()
    return ClaudeCommsDrafter(_anthropic_client(settings.anthropic_api_key))


# The date forecasts are measured from; overridden in tests.
def get_today() -> date:
    return utc_today()


# Whether the update's thread is paused at notify_user waiting for exactly this update.
def _paused_for(graph, update: Update) -> bool:
    state = graph.get_state(thread_config(update.email_id))
    # Matching the id guards against a stale thread (e.g. a reset database reusing email ids).
    return any(isinstance(i.value, dict) and i.value.get("update_id") == update.id for i in state.interrupts)


# Accept or reject a pending update by resuming its paused intake thread.
#
# The update's status is the source of truth; the thread is how the decision is carried out. The
# checkpoint and the domain rows commit on different connections, so they can disagree: an update
# made before review moved into the graph has no thread, and a thread can finish while the commit
# after it fails. When no pause is waiting for this update, the same decision is applied directly.
@router.post("/{update_id}/decision", response_model=ReviewResult)
def decision(
    update_id: int,
    body: DecisionIn,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    checkpointer: BaseCheckpointSaver = Depends(get_checkpointer),
    explainer: ImpactExplainer = Depends(get_impact_explainer),
    drafter: CommsDrafter = Depends(get_comms_drafter),
    today: date = Depends(get_today),
) -> ReviewResult:
    update = _owned_update(session, user_id, update_id, lock=True)
    if update.status != ReviewStatus.pending:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This update was already {update.status.value}")

    graph = build_intake_graph(session, checkpointer, explainer=explainer, today=lambda: today, drafter=drafter)
    if _paused_for(graph, update):
        final = graph.invoke(Command(resume=body.decision), thread_config(update.email_id))
        review = Review(**final["review"])
        superseded = final.get("superseded", [])
        via = "graph"
    else:
        logger.warning(
            "decision_without_paused_thread user_id=%s update_id=%s thread=%s",
            user_id, update.id, thread_config(update.email_id)["configurable"]["thread_id"],
        )
        review = decide(session, update, body.decision)
        superseded = []
        if review.status == "accepted":  # the graph's impact and comms_draft nodes, done by hand
            rows = assess_shipment(session, update.shipment_id, explainer=explainer, today=today)
            superseded = discard_pending_drafts(session, update.shipment_id, keep_update_id=update.id)
            if should_notify(worst_risk(r.risk_level for r in rows)):
                draft_department_messages(session, update.id, drafter=drafter)
        via = "direct"
    # Older reviews whose drafts this accept discarded have nothing left to wait for.
    close_comms_reviews(graph, session, superseded, {"superseded_by": update.id})
    session.commit()
    logger.info("update_reviewed user_id=%s update_id=%s status=%s via=%s", user_id, update.id, review.status, via)
    return ReviewResult(id=update.id, status=review.status, applied=review.applied, conflicts=review.conflicts)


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


# MP3 of the update's stored summary. The text never comes from the browser, so this route
# cannot be used as a general text-to-speech service on the account's ElevenLabs quota.
@router.post("/{update_id}/speak", response_class=Response)
def speak(
    update_id: int,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    speaker: Speaker = Depends(get_speaker),
    cache: SpeechCache = Depends(get_speech_cache),
) -> Response:
    update = _owned_update(session, user_id, update_id)
    key = (update.id, update.summary)
    audio = cache.get(key)
    if audio is None:
        try:
            audio = speaker(update.summary)
        except SpeechError as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
        cache.put(key, audio)
    return Response(content=audio, media_type="audio/mpeg")
