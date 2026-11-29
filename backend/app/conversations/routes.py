"""HTTP routes for order conversations (the history sidebar)."""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select

from app.auth import require_user
from app.conversations.schemas import ConversationOut, ConversationPatch, ConversationSummary
from app.db import get_session
from app.models import IntakeConversation
from app.po.service import build_shipment_out

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/conversations", tags=["conversations"])


# Load a conversation owned by this user, or 404 (also for other users' ids, so ids can't be probed).
def owned_conversation(session: Session, user_id: str, conversation_id: int) -> IntakeConversation:
    conv = session.get(IntakeConversation, conversation_id)
    if conv is None or conv.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return conv


# A conversation is booked once a shipment has been created from it.
def _summary_fields(conv: IntakeConversation) -> dict:
    return {
        "id": conv.id,
        "title": conv.title,
        "status": "booked" if conv.shipment_id else "draft",
        "updated_at": conv.updated_at,
    }


# The full thread for the chat view.
def _out(session: Session, conv: IntakeConversation) -> ConversationOut:
    return ConversationOut(
        **_summary_fields(conv),
        messages=conv.messages,
        draft=conv.draft,
        shipment=build_shipment_out(session, conv.shipment_id) if conv.shipment_id else None,
        created_at=conv.created_at,
    )


# The signed-in user's conversations, most recently touched first.
@router.get("", response_model=list[ConversationSummary])
def list_conversations(user_id: str = Depends(require_user), session: Session = Depends(get_session)):
    rows = session.exec(
        select(IntakeConversation)
        .where(IntakeConversation.user_id == user_id)
        .order_by(IntakeConversation.updated_at.desc(), IntakeConversation.id.desc())
    )
    return [ConversationSummary(**_summary_fields(c)) for c in rows]


# Start an empty conversation for a new order.
@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
def create_conversation(user_id: str = Depends(require_user), session: Session = Depends(get_session)):
    conv = IntakeConversation(user_id=user_id)
    session.add(conv)
    session.commit()
    session.refresh(conv)
    logger.info("conversation_created user_id=%s conversation_id=%s", user_id, conv.id)
    return _out(session, conv)


# One conversation with its messages, draft and shipment.
@router.get("/{conversation_id}", response_model=ConversationOut)
def get_conversation(
    conversation_id: int, user_id: str = Depends(require_user), session: Session = Depends(get_session)
):
    return _out(session, owned_conversation(session, user_id, conversation_id))


# Save the fields the client sent; omitted fields are left alone.
@router.patch("/{conversation_id}", response_model=ConversationOut)
def update_conversation(
    conversation_id: int,
    body: ConversationPatch,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
):
    conv = owned_conversation(session, user_id, conversation_id)
    sent = body.model_fields_set
    if "title" in sent and body.title is not None:
        conv.title = body.title
    if "messages" in sent and body.messages is not None:
        # Assign a new list: JSONB columns do not track in-place changes.
        conv.messages = [m.model_dump() for m in body.messages]
    if "draft" in sent:
        conv.draft = body.draft
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return _out(session, conv)


# Delete a conversation from the history. Only the chat goes: a booked order's shipment, tasks and
# timeline stay on the Dashboard (the link lives on this row, so nothing cascades from it).
@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: int, user_id: str = Depends(require_user), session: Session = Depends(get_session)
) -> None:
    conv = owned_conversation(session, user_id, conversation_id)
    shipment_id = conv.shipment_id
    session.delete(conv)
    session.commit()
    logger.info(
        "conversation_deleted user_id=%s conversation_id=%s booked=%s shipment_id=%s",
        user_id, conversation_id, shipment_id is not None, shipment_id,
    )
