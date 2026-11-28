"""Shapes for PO intake: what Claude extracts, what the card sends back, what confirm returns."""

from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import ShipmentStatus, TaskStatus

# ---------- What Claude extracts (every field optional: unknown stays None) ----------


class ParsedItem(BaseModel):
    sku: Optional[str] = Field(default=None, description="SKU or item code exactly as written; null if not given")
    name: Optional[str] = Field(default=None, description="Product name or description; null if not given")
    quantity: Optional[int] = Field(default=None, description="Number of units ordered; null if not given")


class ParsedPO(BaseModel):
    po_number: Optional[str] = Field(default=None, description="Purchase order number exactly as written; null if not given")
    supplier_name: Optional[str] = Field(default=None, description="Supplier or factory name; null if not given")
    items: list[ParsedItem] = Field(default_factory=list, description="Ordered items; empty if none are given")
    expected_ready_date: Optional[date] = Field(
        default=None, description="Date the goods will be ready (cargo ready date); null if not given"
    )


# ---------- /api/po/parse ----------


class ParseRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)

    # Reject whitespace-only messages, which min_length lets through.
    @field_validator("text")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text is blank")
        return v


class SupplierMatch(BaseModel):
    contact_id: int
    name: str
    company: Optional[str]


class ProductMatch(BaseModel):
    product_id: int
    sku: str
    name: str


class ParseResponse(BaseModel):
    parsed: ParsedPO
    supplier_match: Optional[SupplierMatch]
    # One entry per parsed item, in order; None where no existing product matched.
    product_matches: list[Optional[ProductMatch]]


# ---------- /api/po/confirm ----------


class ConfirmItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    sku: Optional[str] = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    quantity: int = Field(gt=0)


class ConfirmRequest(BaseModel):
    # Strip first so "   " fails min_length instead of being saved.
    model_config = ConfigDict(str_strip_whitespace=True)

    po_number: str = Field(min_length=1, max_length=64)
    supplier_name: str = Field(min_length=1, max_length=200)
    # Only needed when the supplier matches no existing contact.
    # A shape check only; whether the inbox exists is learned when mail bounces.
    supplier_email: Optional[str] = Field(default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    items: list[ConfirmItem] = Field(min_length=1)
    expected_ready_date: Optional[date] = None
    # The intake conversation this PO came from; booking it links the shipment to that thread.
    conversation_id: Optional[int] = None


class TaskOut(BaseModel):
    id: int
    description: str
    party_name: Optional[str]
    due_at: datetime
    status: TaskStatus


class ItemOut(BaseModel):
    sku: str
    name: str
    quantity: int


class ShipmentOut(BaseModel):
    shipment_id: int
    status: ShipmentStatus
    po_id: int
    po_number: str
    supplier_name: str
    supplier_created: bool
    expected_ready_date: Optional[date]
    # True when task due dates are placeholders because no ready date was given.
    due_dates_estimated: bool
    items: list[ItemOut]
    tasks: list[TaskOut]
