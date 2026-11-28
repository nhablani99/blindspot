"""Reviewing department drafts, and the internal team channels they are posted to.

Who sees what:
- Drafts belong to the shipment's owner (the Clerk user on its PO); only they approve or discard.
- A department's channel shows the caller's own shipments' posts, plus those of every owner whose
  team has the caller in that department (team_members). Anyone who can see a post can acknowledge it.
- Anything else is a 404, so ids belonging to other accounts are never confirmed to exist.

Approving posts to the channel; nothing is emailed. When an update's last draft is settled, its
paused comms_review thread is resumed so it ends (app/intake/graph.py).
"""

import logging
from datetime import UTC, datetime
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, field_validator
from sqlalchemy import and_, func, or_
from sqlmodel import Session, select

from app.auth import require_user
from app.checkpoint import get_checkpointer
from app.db import get_session
from app.intake.graph import build_intake_graph, close_comms_reviews
from app.models import ChannelPost, Department, MessageSent, PurchaseOrder, Shipment, TeamMember, Update

logger = logging.getLogger(__name__)

router = APIRouter(tags=["comms"])

MAX_EDITED_BODY_CHARS = 2000
DEFAULT_CHANNEL_LIMIT = 50


# ---------- Schemas ----------


class ApproveIn(BaseModel):
    body: Optional[str] = None  # the edited message; omitted to post the draft as written

    # An edit is trimmed, and must leave something to post that fits.
    @field_validator("body")
    @classmethod
    def _clean(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("The message cannot be empty")
        if len(value) > MAX_EDITED_BODY_CHARS:
            raise ValueError(f"The message must be at most {MAX_EDITED_BODY_CHARS} characters")
        return value


class DraftOut(BaseModel):
    id: int
    department: Department
    subject: str
    body: str
    status: str
    update_id: Optional[int]
    email_id: Optional[int]  # the source email; None once its update is gone


class ChannelPostOut(BaseModel):
    id: int
    department: Department
    shipment_id: int
    po_number: str
    body: str
    posted_at: datetime
    email_id: Optional[int]  # the source email (readable by the shipment's owner)
    acknowledged_by: Optional[str]
    acknowledged_by_name: Optional[str]  # the team member's name; None for the owner or unknown users
    acknowledged_at: Optional[datetime]
    reminded_at: Optional[datetime]  # when the memory agent reminded the channel nobody had said "Got it"
    # Whether the viewer owns the shipment, and so can open its page and source email (members cannot).
    viewer_is_owner: bool


class ApproveOut(BaseModel):
    draft: DraftOut
    post: ChannelPostOut


class ChannelSummary(BaseModel):
    department: Department
    unacknowledged: int


# ---------- Access ----------


# The owners whose posts in this department the user may read: themselves and every team that has them there.
def _readable_owners(session: Session, user_id: str, department: Department) -> set[str]:
    teams = session.exec(
        select(TeamMember.owner_user_id).where(TeamMember.user_id == user_id, TeamMember.department == department)
    ).all()
    return {user_id, *teams}


# Every post the user may read, as a SQL condition on ChannelPost joined to its PurchaseOrder:
# their own shipments' posts in any department, plus each team's posts in the member's department.
def _readable_posts_clause(session: Session, user_id: str):
    memberships = session.exec(select(TeamMember.owner_user_id, TeamMember.department).where(TeamMember.user_id == user_id)).all()
    return or_(
        PurchaseOrder.user_id == user_id,
        *(and_(PurchaseOrder.user_id == owner, ChannelPost.department == department) for owner, department in memberships),
    )


# The departments whose channel the user can open: all of them for an owner, else their memberships.
def _readable_departments(session: Session, user_id: str) -> list[Department]:
    owns = session.exec(select(PurchaseOrder.id).where(PurchaseOrder.user_id == user_id).limit(1)).first()
    if owns is not None:
        return list(Department)
    member_of = set(session.exec(select(TeamMember.department).where(TeamMember.user_id == user_id)).all())
    return [d for d in Department if d in member_of] or list(Department)


# The user's department draft, or a 404; locked with its update's other drafts so settling them is serialized.
def _owned_draft(session: Session, user_id: str, message_id: int) -> MessageSent:
    message = session.exec(
        select(MessageSent)
        .join(Shipment, Shipment.id == MessageSent.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(MessageSent.id == message_id, MessageSent.department.is_not(None), PurchaseOrder.user_id == user_id)
    ).first()
    if message is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    # Lock every draft of the same update (id order, so two requests cannot deadlock): two drafts
    # settled at once then cannot both think the other is still pending and leave the thread paused.
    siblings = MessageSent.update_id == message.update_id if message.update_id is not None else MessageSent.id == message.id
    session.exec(select(MessageSent).where(siblings, MessageSent.department.is_not(None)).order_by(MessageSent.id).with_for_update()).all()
    session.refresh(message)
    if message.status != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT, f"This draft was already {message.status}")
    return message


# The post if the user can read it, or a 404.
def _readable_post(session: Session, user_id: str, post_id: int, *, lock: bool = False) -> tuple[ChannelPost, PurchaseOrder]:
    query = (
        select(ChannelPost, PurchaseOrder)
        .join(Shipment, Shipment.id == ChannelPost.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(ChannelPost.id == post_id)
    )
    if lock:
        query = query.with_for_update(of=ChannelPost)  # two "Got it" clicks at once: the first wins
    row = session.exec(query).first()
    if row is None or row[1].user_id not in _readable_owners(session, user_id, row[0].department):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Post not found")
    return row


# ---------- Output ----------


# The draft with its source email's id.
def _draft_out(session: Session, message: MessageSent) -> DraftOut:
    update = session.get(Update, message.update_id) if message.update_id else None
    return DraftOut(
        id=message.id,
        department=message.department,
        subject=message.subject,
        body=message.body,
        status=message.status,
        update_id=message.update_id,
        email_id=update.email_id if update else None,
    )


# The acknowledger's name on the owner's team, when they are on it.
def _member_name(session: Session, owner_user_id: str, user_id: Optional[str]) -> Optional[str]:
    if user_id is None:
        return None
    return session.exec(
        select(TeamMember.name).where(TeamMember.owner_user_id == owner_user_id, TeamMember.user_id == user_id)
    ).first()


# The post as a channel shows it to `viewer`.
def _post_out(session: Session, post: ChannelPost, po: PurchaseOrder, viewer: str) -> ChannelPostOut:
    message = session.get(MessageSent, post.message_id)
    update = session.get(Update, message.update_id) if message and message.update_id else None
    return ChannelPostOut(
        id=post.id,
        department=post.department,
        shipment_id=post.shipment_id,
        po_number=po.po_number,
        body=post.body,
        posted_at=post.posted_at,
        email_id=update.email_id if update else None,
        acknowledged_by=post.acknowledged_by,
        acknowledged_by_name=_member_name(session, po.user_id, post.acknowledged_by),
        acknowledged_at=post.acknowledged_at,
        reminded_at=post.reminded_at,
        viewer_is_owner=po.user_id == viewer,
    )


# ---------- Live stream (app/notifications/routes.py) ----------


# The newest post id overall; a stream announces only posts after it.
def latest_post_id(session: Session) -> int:
    return session.exec(select(func.max(ChannelPost.id))).one() or 0


# The user's readable posts that are newer than `after_id` or were acknowledged since `since`.
# Bounded by what happened during one stream, not by the size of the channels.
def stream_posts(session: Session, user_id: str, *, after_id: int, since: datetime) -> list[ChannelPostOut]:
    rows = session.exec(
        select(ChannelPost, PurchaseOrder)
        .join(Shipment, Shipment.id == ChannelPost.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(_readable_posts_clause(session, user_id), or_(ChannelPost.id > after_id, ChannelPost.acknowledged_at >= since))
        .order_by(ChannelPost.id)
    ).all()
    return [_post_out(session, post, po, user_id) for post, po in rows]


# The user's readable posts the memory agent reminded at or after `since` and that are still unacknowledged.
def stream_reminded_posts(session: Session, user_id: str, *, since: datetime) -> list[ChannelPostOut]:
    rows = session.exec(
        select(ChannelPost, PurchaseOrder)
        .join(Shipment, Shipment.id == ChannelPost.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(_readable_posts_clause(session, user_id), ChannelPost.reminded_at >= since, ChannelPost.acknowledged_at.is_(None))
        .order_by(ChannelPost.id)
    ).all()
    return [_post_out(session, post, po, user_id) for post, po in rows]


# ---------- Settling a draft ----------


# When none of the update's drafts is pending any more, resume its review thread so it ends.
def _close_review_if_settled(session: Session, checkpointer: BaseCheckpointSaver, update_id: Optional[int]) -> None:
    if update_id is None:
        return
    drafts = session.exec(
        select(MessageSent).where(MessageSent.update_id == update_id, MessageSent.department.is_not(None))
    ).all()
    if any(m.status == "draft" for m in drafts):
        return
    outcome = {
        "approved": sorted(m.id for m in drafts if m.status == "sent"),
        "discarded": sorted(m.id for m in drafts if m.status == "discarded"),
    }
    close_comms_reviews(build_intake_graph(session, checkpointer), session, [update_id], outcome)


# Post the draft (edited or as written) to its department's channel.
@router.post("/api/messages/{message_id}/approve", response_model=ApproveOut)
def approve(
    message_id: int,
    payload: Optional[ApproveIn] = Body(default=None),
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    checkpointer: BaseCheckpointSaver = Depends(get_checkpointer),
) -> ApproveOut:
    message = _owned_draft(session, user_id, message_id)
    edited = payload is not None and payload.body is not None
    if edited:
        message.body = payload.body
    message.status, message.sent_at = "sent", datetime.now(UTC)
    post = ChannelPost(department=message.department, shipment_id=message.shipment_id, message_id=message.id, body=message.body)
    session.add_all([message, post])
    session.flush()
    _close_review_if_settled(session, checkpointer, message.update_id)
    session.commit()
    logger.info(
        "comms_draft_approved user_id=%s message_id=%s post_id=%s department=%s edited=%s",
        user_id, message.id, post.id, message.department.value, edited,
    )
    po = session.exec(select(PurchaseOrder).join(Shipment, Shipment.po_id == PurchaseOrder.id).where(Shipment.id == post.shipment_id)).one()
    return ApproveOut(draft=_draft_out(session, message), post=_post_out(session, post, po, user_id))


# Drop the draft without posting it.
@router.post("/api/messages/{message_id}/discard", response_model=DraftOut)
def discard(
    message_id: int,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    checkpointer: BaseCheckpointSaver = Depends(get_checkpointer),
) -> DraftOut:
    message = _owned_draft(session, user_id, message_id)
    message.status = "discarded"
    session.add(message)
    session.flush()
    _close_review_if_settled(session, checkpointer, message.update_id)
    session.commit()
    logger.info("comms_draft_discarded user_id=%s message_id=%s department=%s", user_id, message.id, message.department.value)
    return _draft_out(session, message)


# The shipment's department drafts waiting for review, in the order they were drafted.
@router.get("/api/shipments/{shipment_id}/drafts", response_model=list[DraftOut])
def shipment_drafts(shipment_id: int, user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> list[DraftOut]:
    owned = session.exec(
        select(Shipment.id).join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id).where(Shipment.id == shipment_id, PurchaseOrder.user_id == user_id)
    ).first()
    if owned is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shipment not found")
    rows = session.exec(
        select(MessageSent)
        .where(MessageSent.shipment_id == shipment_id, MessageSent.department.is_not(None), MessageSent.status == "draft")
        .order_by(MessageSent.id)
    ).all()
    return [_draft_out(session, m) for m in rows]


# ---------- Channels ----------


# The channels the user can open, with how many posts in each still wait for a "Got it".
@router.get("/api/channels", response_model=list[ChannelSummary])
def list_channels(user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> list[ChannelSummary]:
    summaries = []
    for department in _readable_departments(session, user_id):
        owners = _readable_owners(session, user_id, department)
        waiting = session.exec(
            select(func.count(ChannelPost.id))
            .join(Shipment, Shipment.id == ChannelPost.shipment_id)
            .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
            .where(ChannelPost.department == department, PurchaseOrder.user_id.in_(owners), ChannelPost.acknowledged_at.is_(None))
        ).one()
        summaries.append(ChannelSummary(department=department, unacknowledged=waiting))
    return summaries


# One department's posts the user can read, newest first.
@router.get("/api/channels/{department}", response_model=list[ChannelPostOut])
def channel(
    department: Department,
    limit: int = Query(DEFAULT_CHANNEL_LIMIT, ge=1, le=200),
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
) -> list[ChannelPostOut]:
    owners = _readable_owners(session, user_id, department)
    rows = session.exec(
        select(ChannelPost, PurchaseOrder)
        .join(Shipment, Shipment.id == ChannelPost.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(ChannelPost.department == department, PurchaseOrder.user_id.in_(owners))
        .order_by(ChannelPost.posted_at.desc(), ChannelPost.id.desc())
        .limit(limit)
    ).all()
    return [_post_out(session, post, po, user_id) for post, po in rows]


# "Got it": the first person to acknowledge a post is recorded; later clicks get a 409.
@router.post("/api/channel-posts/{post_id}/acknowledge", response_model=ChannelPostOut)
def acknowledge(post_id: int, user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> ChannelPostOut:
    post, po = _readable_post(session, user_id, post_id, lock=True)
    if post.acknowledged_at is not None:
        who = _member_name(session, po.user_id, post.acknowledged_by) or "someone else"
        raise HTTPException(status.HTTP_409_CONFLICT, f"Already acknowledged by {who}")
    post.acknowledged_by, post.acknowledged_at = user_id, datetime.now(UTC)
    session.add(post)
    session.commit()
    logger.info("channel_post_acknowledged user_id=%s post_id=%s department=%s", user_id, post.id, post.department.value)
    return _post_out(session, post, po, user_id)
