"""Notifications: the signed-in user's pending updates, as a list and as a live stream.

The stream also carries team channel posts (app/comms/routes.py) and the memory agent's alerts and
channel reminders (app/agents/), so a tab keeps one connection.

Deciding an update and reading it aloud live in app/updates/routes.py.
"""

import logging
import math
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Optional

import anyio
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select
from sse_starlette import EventSourceResponse

from app.auth import require_user
from app.agents.memory import alerts_after, recent_alerts_floor
from app.agents.routes import AlertOut, alert_out
from app.comms.routes import ChannelPostOut, latest_post_id, stream_posts, stream_reminded_posts
from app.db import engine, get_session
from app.models import Email, EventType, IntakeConversation, PurchaseOrder, ReviewStatus, Shipment, TimelineEvent, Update
from app.notifications.stream import Versions, notification_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

CHECK_CLOSELY_BELOW = 0.7  # confidence under this asks for a closer look, as does any fuzzy link


class SourceEmail(BaseModel):
    id: int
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


# The user's pending updates, newest first, with what a card shows.
def pending_notifications(session: Session, user_id: str) -> list[Notification]:
    rows = session.exec(
        select(Update, Email, PurchaseOrder)
        .join(Email, Email.id == Update.email_id)
        .join(Shipment, Shipment.id == Update.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(PurchaseOrder.user_id == user_id, Update.status == ReviewStatus.pending)
        .order_by(Update.created_at.desc(), Update.id.desc())
    ).all()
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
            email=SourceEmail(id=e.id, subject=e.subject, from_address=e.from_address, received_at=e.received_at, folder=e.folder),
            link_method=e.link_method,
            link_confidence=e.link_confidence,
            check_closely=e.link_method != "exact" or u.confidence < CHECK_CLOSELY_BELOW,
        )
        for u, e, po in rows
    ]


# The user's pending updates, newest first.
@router.get("", response_model=list[Notification])
def list_notifications(user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> list[Notification]:
    return pending_notifications(session, user_id)


# ---------- Live stream ----------


# Each of the user's shipments' version: when its row last changed and how many facts its timeline
# holds. Counting events (not taking the newest id) also catches an accept that commits late, and
# an accept that adds a fact without changing any shipment column. One grouped query.
def shipment_versions(session: Session, user_id: str) -> Versions:
    rows = session.exec(
        select(Shipment.id, Shipment.updated_at, func.count(TimelineEvent.id))
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .outerjoin(TimelineEvent, TimelineEvent.shipment_id == Shipment.id)
        .where(PurchaseOrder.user_id == user_id)
        .group_by(Shipment.id, Shipment.updated_at)
    ).all()
    return {shipment_id: (updated_at, events) for shipment_id, updated_at, events in rows}


@dataclass(frozen=True)
class StreamTiming:
    poll_seconds: float = 3
    # Streams end after this long so the browser reconnects with a fresh Clerk token; a signed-out
    # user stops receiving updates within this window.
    lifetime_seconds: float = 300


SessionFactory = Callable[[], AbstractContextManager[Session]]


# Short-lived sessions for each poll (a request-scoped session would hold a connection for the
# whole stream); overridden in tests.
def get_session_factory() -> SessionFactory:
    return lambda: Session(engine)


# Poll interval and stream lifetime; overridden in tests.
def get_stream_timing() -> StreamTiming:
    return StreamTiming()


# Server-sent events of the user's pending updates (a snapshot, then additions and removals) and of
# changes to their shipments.
# Auth is checked once at connect; the stream only ever reads this user's rows.
@router.get("/stream")
async def stream(
    user_id: str = Depends(require_user),
    session_factory: SessionFactory = Depends(get_session_factory),
    timing: StreamTiming = Depends(get_stream_timing),
) -> EventSourceResponse:
    # Read the pending list in a worker thread (the database driver is synchronous).
    def read() -> list[Notification]:
        with session_factory() as session:
            return pending_notifications(session, user_id)

    # The pending list, without blocking the event loop.
    async def fetch() -> list[Notification]:
        return await anyio.to_thread.run_sync(read)

    # Read every shipment's version in a worker thread.
    def read_versions() -> Versions:
        with session_factory() as session:
            return shipment_versions(session, user_id)

    # The shipment versions, without blocking the event loop.
    async def fetch_versions() -> Versions:
        return await anyio.to_thread.run_sync(read_versions)

    # Where this stream's channel events start: posts after the newest one now, acks from now on.
    # Alerts instead replay the user's recent ones, so none written while the page was closed is lost.
    with session_factory() as session:
        after_id = latest_post_id(session)
        after_alert_id = recent_alerts_floor(session, user_id)
    opened_at = datetime.now(UTC)

    # Team channel posts that are new or newly acknowledged during this stream, in a worker thread.
    def read_posts() -> list[ChannelPostOut]:
        with session_factory() as session:
            return stream_posts(session, user_id, after_id=after_id, since=opened_at)

    # The channel changes, without blocking the event loop.
    async def fetch_posts() -> list[ChannelPostOut]:
        return await anyio.to_thread.run_sync(read_posts)

    # The memory agent's recent alerts for this user (the last 20 at connect, then new ones), in a worker thread.
    def read_alerts() -> list[AlertOut]:
        with session_factory() as session:
            return [alert_out(a) for a in alerts_after(session, user_id, after_id=after_alert_id)]

    # The new alerts, without blocking the event loop.
    async def fetch_alerts() -> list[AlertOut]:
        return await anyio.to_thread.run_sync(read_alerts)

    # Channel posts the memory agent reminded during this stream, in a worker thread.
    def read_reminders() -> list[ChannelPostOut]:
        with session_factory() as session:
            return stream_reminded_posts(session, user_id, since=opened_at)

    # The reminded posts, without blocking the event loop.
    async def fetch_reminders() -> list[ChannelPostOut]:
        return await anyio.to_thread.run_sync(read_reminders)

    polls = math.ceil(timing.lifetime_seconds / timing.poll_seconds) if timing.poll_seconds else 0
    logger.info("notification_stream_open user_id=%s polls=%d", user_id, polls)
    return EventSourceResponse(
        notification_events(
            fetch,
            poll_seconds=timing.poll_seconds,
            polls=polls,
            fetch_versions=fetch_versions,
            fetch_posts=fetch_posts,
            fetch_alerts=fetch_alerts,
            fetch_reminders=fetch_reminders,
        ),
        ping=15,  # keeps proxies from closing a quiet connection
    )
