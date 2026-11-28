"""Shapes for the intake agent: what Claude extracts from an email, and what a run reports."""

from datetime import date
from typing import Optional

from pydantic import BaseModel, Field

from app.models import EventType


class ExtractedUpdate(BaseModel):
    """Every field optional: what the email does not state stays None."""

    event_type: Optional[EventType] = Field(default=None, description="What happened to the shipment; null if unclear")
    container_no: Optional[str] = Field(default=None, description="Container number exactly as written; null if not given")
    booking_no: Optional[str] = Field(default=None, description="Booking number exactly as written; null if not given")
    bl_no: Optional[str] = Field(default=None, description="Bill of lading number exactly as written; null if not given")
    po_reference: Optional[str] = Field(default=None, description="Purchase order number exactly as written; null if not given")
    new_eta: Optional[date] = Field(default=None, description="New estimated arrival date; null if not given")
    vessel: Optional[str] = Field(default=None, description="Vessel name the cargo is now on; null if not given")
    summary: Optional[str] = Field(default=None, description="One plain sentence saying what changed, under 140 characters")
    confidence: Optional[float] = Field(
        default=None, description="0 to 1: how clearly this email states a real change to one shipment"
    )


class IntakeRunResult(BaseModel):
    processed: int  # emails looked at in this run
    linked: int  # matched a shipment and produced a pending update
    unlinked: int  # matched nothing; marked processed so they are not re-sent to Claude
    failed: int  # could not be read; left unprocessed for the next run
