"""Shapes for the order conversations behind the history sidebar."""

import json
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.po.schemas import ShipmentOut

MAX_MESSAGES = 200
MAX_DRAFT_BYTES = 50_000

ConversationStatus = Literal["draft", "booked"]


class ChatMessage(BaseModel):
    role: Literal["user", "agent"]
    text: str = Field(max_length=20_000)
    tone: Optional[Literal["error"]] = None


class ConversationPatch(BaseModel):
    """Every field optional; only fields present in the request are changed."""

    title: Optional[str] = Field(default=None, min_length=1, max_length=120)
    messages: Optional[list[ChatMessage]] = Field(default=None, max_length=MAX_MESSAGES)
    # The confirmation card's form state, owned by the frontend; stored as-is but capped in size.
    draft: Optional[dict[str, Any]] = None

    # Refuse drafts big enough to be abuse rather than a PO form.
    @field_validator("draft")
    @classmethod
    def draft_size(cls, v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if v is not None and len(json.dumps(v)) > MAX_DRAFT_BYTES:
            raise ValueError(f"draft is larger than {MAX_DRAFT_BYTES} bytes")
        return v


class ConversationSummary(BaseModel):
    id: int
    title: str
    status: ConversationStatus
    updated_at: datetime


class ConversationOut(ConversationSummary):
    messages: list[ChatMessage]
    draft: Optional[dict[str, Any]]
    shipment: Optional[ShipmentOut]
    created_at: datetime
