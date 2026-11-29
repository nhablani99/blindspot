"""Blindspot database model (see "Blindspot — Database Model").

Deliberate departures from the design doc, agreed in review:
- Enums are stored as plain text with a CHECK constraint, not PostgreSQL ENUM
  types, so adding a value later is a small migration.
- Timestamps are timezone-aware (timestamptz) and default to UTC now.
- Money uses Decimal / NUMERIC(12,2), never float.
- Every foreign key column is indexed (PostgreSQL does not do this itself).
- updated_at refreshes on every ORM update.
- Each foreign key states what happens when its parent row is deleted.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Optional

from sqlalchemy import CheckConstraint, Column, Computed, DateTime, Index, LargeBinary, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlmodel import Field, SQLModel

# Size of the text embeddings used by the assistant's email search (Voyage AI, app/assistant/embeddings.py).
EMBEDDING_DIMENSIONS = 1024


# Current time in UTC, timezone-aware; the default for every timestamp column.
def now() -> datetime:
    return datetime.now(UTC)


# A text column restricted to an enum's values by a CHECK constraint.
def text_enum(enum_cls: type[Enum], *, nullable: bool = False, default: Enum | None = None) -> Column:
    return Column(
        SAEnum(
            enum_cls,
            native_enum=False,
            create_constraint=True,
            length=32,
            name=f"ck_{enum_cls.__name__.lower()}",
            values_callable=lambda members: [m.value for m in members],
        ),
        nullable=nullable,
        default=default,
    )


# ---------- Enums (fixed choices, stored as text) ----------


class ContactRole(str, Enum):
    factory = "factory"
    forwarder = "forwarder"
    carrier = "carrier"
    broker = "broker"
    trucker = "trucker"
    warehouse = "warehouse"
    internal = "internal"  # marketing, finance, ops...


class ShipmentStatus(str, Enum):
    booked = "booked"
    in_transit = "in_transit"
    at_port = "at_port"
    customs_hold = "customs_hold"
    cleared = "cleared"
    out_for_delivery = "out_for_delivery"
    delivered = "delivered"


class EventType(str, Enum):
    eta_change = "eta_change"
    vessel_change = "vessel_change"
    customs_hold = "customs_hold"
    customs_cleared = "customs_cleared"
    document_received = "document_received"
    pickup_confirmed = "pickup_confirmed"
    delivered = "delivered"
    other = "other"


class ReviewStatus(str, Enum):
    pending = "pending"
    accepted = "accepted"
    rejected = "rejected"


class RiskLevel(str, Enum):
    """Stockout risk for a product on an inbound shipment (see app/impact/engine.py)."""

    high = "high"  # runs out before the stock is available, with a promotion during the gap
    medium = "medium"  # runs out before the stock is available
    unknown = "unknown"  # no ETA, so no available date to compare against
    low = "low"  # lasts until the stock is available, with fewer than 3 days to spare
    none = "none"


class Department(str, Enum):
    """An internal team that receives channel posts (see app/comms/routing.py for who gets what)."""

    marketing = "marketing"
    store = "store"
    operations = "operations"
    support = "support"


class TaskStatus(str, Enum):
    waiting = "waiting"
    done = "done"
    overdue = "overdue"
    escalated = "escalated"  # too many reminders, or a reminder rule failed -> user must act


class AlertKind(str, Enum):
    """Something the memory agent did or needs, told to the shipment's owner (app/agents/memory.py)."""

    reminder_sent = "reminder_sent"  # an automatic reminder email went out
    escalated = "escalated"  # a task needs the user: a rule failed, or 3 reminders went unanswered
    task_ambiguous = "task_ambiguous"  # an accepted update could close more than one task, so it closed none


# ---------- People & products ----------


class Contact(SQLModel, table=True):
    __tablename__ = "contacts"
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: str = Field(index=True)  # Clerk user whose address book this is; never shared across accounts
    name: str
    email: str = Field(index=True)
    company: Optional[str] = None
    role: ContactRole = Field(sa_column=text_enum(ContactRole))
    department: Optional[str] = None  # for internal contacts: "marketing"


class Product(SQLModel, table=True):
    __tablename__ = "products"
    # Each user's catalog and stock figures are their own; SKUs come from their own system, so two can share one.
    __table_args__ = (UniqueConstraint("user_id", "sku", name="uq_products_user_sku"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: str = Field(index=True)  # Clerk user whose catalog this is
    sku: str = Field(index=True)
    name: str
    stock_on_hand: int = 0
    daily_sales_rate: float = 0  # units sold per day (a rate, not money)
    next_promo_date: Optional[date] = None


# ---------- Orders ----------


class PurchaseOrder(SQLModel, table=True):
    __tablename__ = "purchase_orders"
    # PO numbers come from each customer's own system, so two users can share one.
    __table_args__ = (UniqueConstraint("user_id", "po_number", name="uq_purchase_orders_user_po_number"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    po_number: str = Field(index=True)
    user_id: str = Field(index=True)  # Clerk user who created it
    # A contact that supplies POs cannot be deleted out from under them.
    supplier_id: int = Field(foreign_key="contacts.id", ondelete="RESTRICT", index=True)
    expected_ready_date: Optional[date] = None
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))


class POItem(SQLModel, table=True):
    __tablename__ = "po_items"
    id: Optional[int] = Field(default=None, primary_key=True)
    # Items are part of their PO and go with it.
    po_id: int = Field(foreign_key="purchase_orders.id", ondelete="CASCADE", index=True)
    product_id: int = Field(foreign_key="products.id", ondelete="RESTRICT", index=True)
    quantity: int
    unit_price: Optional[Decimal] = Field(default=None, max_digits=12, decimal_places=2)


# ---------- Shipments ----------


class Shipment(SQLModel, table=True):
    __tablename__ = "shipments"
    id: Optional[int] = Field(default=None, primary_key=True)
    # A PO's shipment history is kept: delete the shipments first, on purpose.
    po_id: int = Field(foreign_key="purchase_orders.id", ondelete="RESTRICT", index=True)
    status: ShipmentStatus = Field(
        default=ShipmentStatus.booked,
        sa_column=text_enum(ShipmentStatus, default=ShipmentStatus.booked),
    )
    current_eta: Optional[date] = None
    last_free_day: Optional[date] = None
    vessel: Optional[str] = None
    # Every ID other parties use: this is what makes linking a simple query
    container_no: Optional[str] = Field(default=None, index=True)
    booking_no: Optional[str] = Field(default=None, index=True)
    bl_no: Optional[str] = Field(default=None, index=True)
    updated_at: datetime = Field(
        default_factory=now,
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": now},
    )


# ---------- Inbox ----------


class Email(SQLModel, table=True):
    __tablename__ = "emails"
    id: Optional[int] = Field(default=None, primary_key=True)
    message_id: str = Field(unique=True)  # from the mail provider; stops duplicates
    # The Clerk user whose inbox this is; links only ever go to that user's shipments.
    user_id: Optional[str] = Field(default=None, index=True)
    from_address: str
    subject: str
    body: str
    folder: str = "inbox"  # "inbox" or "spam"
    received_at: datetime = Field(sa_type=DateTime(timezone=True))
    # Emails are evidence: deleting a shipment unlinks them instead of losing them.
    shipment_id: Optional[int] = Field(default=None, foreign_key="shipments.id", ondelete="SET NULL", index=True)
    link_method: Optional[str] = None  # "exact", "fuzzy", "manual"
    link_confidence: Optional[float] = None
    processed: bool = False


class Attachment(SQLModel, table=True):
    __tablename__ = "attachments"
    id: Optional[int] = Field(default=None, primary_key=True)
    email_id: int = Field(foreign_key="emails.id", ondelete="CASCADE", index=True)
    filename: str
    # The file itself (PDFs are small; writers cap it at 10 MB). Railway's disk is wiped on redeploy.
    content: Optional[bytes] = Field(default=None, sa_type=LargeBinary)
    extracted_text: Optional[str] = None
    extraction_method: Optional[str] = None  # "pdfplumber" or "claude"


class EmailChunk(SQLModel, table=True):
    """A searchable piece of an email: its cleaned subject and body, or a ~400-word slice of an attachment.

    Written at intake for every email, so full-text search works even without Voyage; the vector is
    filled in when embedding succeeds (app/assistant/indexing.py).
    """

    __tablename__ = "email_chunks"
    __table_args__ = (
        # Cosine HNSW for semantic search. Queries filter by user, so they run with pgvector's iterative
        # scan (hnsw.iterative_scan), which keeps searching until it has enough of that user's rows.
        Index(
            "ix_email_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_email_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )
    id: Optional[int] = Field(default=None, primary_key=True)
    email_id: int = Field(foreign_key="emails.id", ondelete="CASCADE", index=True)
    # None for a chunk of the email itself.
    attachment_id: Optional[int] = Field(default=None, foreign_key="attachments.id", ondelete="CASCADE", index=True)
    user_id: str = Field(index=True)  # the inbox owner, copied from the email so search filters one column
    chunk_index: int  # order within the email or attachment
    text: str
    embedding: Optional[list[float]] = Field(default=None, sa_column=Column(Vector(EMBEDDING_DIMENSIONS), nullable=True))
    # Generated by Postgres from the text: stemmed English words, identifiers kept whole.
    search_vector: Optional[str] = Field(
        default=None,
        sa_column=Column(TSVECTOR, Computed("to_tsvector('english'::regconfig, text)", persisted=True), nullable=True),
    )


# ---------- Review flow ----------


class Update(SQLModel, table=True):
    """A PROPOSED change, waiting in the notification box."""

    __tablename__ = "updates"
    id: Optional[int] = Field(default=None, primary_key=True)
    # The source email must outlive the proposal it produced.
    email_id: int = Field(foreign_key="emails.id", ondelete="RESTRICT", index=True)
    shipment_id: Optional[int] = Field(default=None, foreign_key="shipments.id", ondelete="SET NULL", index=True)
    event_type: EventType = Field(sa_column=text_enum(EventType))
    summary: str  # shown in the notification
    # Replace the whole dict to change it; in-place edits are not tracked.
    extracted: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    confidence: float
    status: ReviewStatus = Field(
        default=ReviewStatus.pending,
        sa_column=text_enum(ReviewStatus, default=ReviewStatus.pending),
    )
    reviewed_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))


class TimelineEvent(SQLModel, table=True):
    """An ACCEPTED fact, shown on the live tracking view."""

    __tablename__ = "timeline_events"
    id: Optional[int] = Field(default=None, primary_key=True)
    shipment_id: int = Field(foreign_key="shipments.id", ondelete="CASCADE", index=True)
    # Source link; unique so one accepted update yields exactly one fact.
    update_id: Optional[int] = Field(
        default=None, foreign_key="updates.id", ondelete="SET NULL", unique=True, index=True
    )
    event_type: EventType = Field(sa_column=text_enum(EventType))
    description: str
    occurred_at: datetime = Field(sa_type=DateTime(timezone=True))


# ---------- Impact (stockout risk) ----------


class ImpactAssessment(SQLModel, table=True):
    """The current stockout forecast for one product on one shipment (app/impact/).

    Each run replaces the shipment's rows, so this is the latest view, not a history.
    """

    __tablename__ = "impact_assessments"
    # One row per product per shipment. Its index also serves lookups by shipment_id alone.
    __table_args__ = (UniqueConstraint("shipment_id", "product_id", name="uq_impact_assessments_shipment_product"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    shipment_id: int = Field(foreign_key="shipments.id", ondelete="CASCADE")
    product_id: int = Field(foreign_key="products.id", ondelete="RESTRICT", index=True)
    stockout_date: Optional[date] = None  # None when the product is not selling
    available_date: Optional[date] = None  # None without an ETA
    gap_days: Optional[int] = None  # None when the available date is unknown
    units_short: Optional[int] = None  # None when the available date is unknown
    risk_level: RiskLevel = Field(sa_column=text_enum(RiskLevel))
    explanation: str
    # Action names from app/impact/explain.py. Replace the whole list to change it.
    suggested_actions: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False))
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))


# ---------- Task memory & outgoing messages ----------


class Task(SQLModel, table=True):
    __tablename__ = "tasks"
    id: Optional[int] = Field(default=None, primary_key=True)
    shipment_id: int = Field(foreign_key="shipments.id", ondelete="CASCADE", index=True)
    # Who we're waiting on; None until known (e.g. the forwarder at PO intake). Never auto-follow-up a None party.
    party_id: Optional[int] = Field(default=None, foreign_key="contacts.id", ondelete="RESTRICT", index=True)
    description: str  # "Pickup confirmation"
    due_at: datetime = Field(sa_type=DateTime(timezone=True))
    status: TaskStatus = Field(
        default=TaskStatus.waiting,
        sa_column=text_enum(TaskStatus, default=TaskStatus.waiting),
    )
    auto_followup: bool = True  # False = always ask the user first
    reminder_count: int = 0
    last_contacted_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    # The accepted update that fulfils this task (e.g. pickup_confirmed). It also picks the reminder
    # template (app/agents/templates.py); None means no automatic reminder and no automatic close.
    completes_on: Optional[EventType] = Field(default=None, sa_column=text_enum(EventType, nullable=True))


class MessageSent(SQLModel, table=True):
    """An outgoing message: to an external contact (email), or to an internal department (channel post)."""

    __tablename__ = "messages_sent"
    __table_args__ = (
        CheckConstraint(
            "(recipient_id IS NULL) <> (department IS NULL)", name="ck_messages_sent_one_destination"
        ),
    )
    id: Optional[int] = Field(default=None, primary_key=True)
    shipment_id: int = Field(foreign_key="shipments.id", ondelete="CASCADE", index=True)
    # Exactly one of recipient_id (an external contact) and department (an internal channel) is set.
    recipient_id: Optional[int] = Field(default=None, foreign_key="contacts.id", ondelete="RESTRICT", index=True)
    department: Optional[Department] = Field(default=None, sa_column=text_enum(Department, nullable=True))
    # The send log outlives the task or update that prompted it.
    task_id: Optional[int] = Field(default=None, foreign_key="tasks.id", ondelete="SET NULL", index=True)
    update_id: Optional[int] = Field(default=None, foreign_key="updates.id", ondelete="SET NULL", index=True)
    subject: str
    body: str
    auto_sent: bool  # True = memory agent sent it without asking
    status: str = "draft"  # draft -> approved -> sent / failed, or draft -> discarded
    sent_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))


# ---------- Internal team channel ----------


class TeamMember(SQLModel, table=True):
    """Someone on an account owner's team who reads one department's channel."""

    __tablename__ = "team_members"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "user_id", "department", name="uq_team_members_owner_user_department"),
    )
    id: Optional[int] = Field(default=None, primary_key=True)
    # The Clerk user whose shipments this team works on; scopes what the member can read.
    owner_user_id: str = Field(index=True)
    user_id: str = Field(index=True)  # the member's own Clerk user
    name: str
    department: Department = Field(sa_column=text_enum(Department))


class ChannelPost(SQLModel, table=True):
    """An approved department message, shown in that department's channel."""

    __tablename__ = "channel_posts"
    __table_args__ = (Index("ix_channel_posts_department_posted_at", "department", "posted_at"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    department: Department = Field(sa_column=text_enum(Department))
    shipment_id: int = Field(foreign_key="shipments.id", ondelete="CASCADE", index=True)
    # Unique: one draft is posted at most once, so a double approve cannot post twice.
    message_id: int = Field(foreign_key="messages_sent.id", ondelete="CASCADE", unique=True)
    body: str
    posted_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))
    # One "Got it" per post: the first person to acknowledge it.
    acknowledged_by: Optional[str] = None  # Clerk user id
    acknowledged_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    # When the memory agent reminded the channel that nobody had said "Got it" (once per post, in-app only).
    reminded_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))


# ---------- Memory agent alerts ----------


class Alert(SQLModel, table=True):
    """What the memory agent tells a shipment's owner. The live stream polls this table, so an alert
    written by the scheduler in one worker reaches a page connected to another."""

    __tablename__ = "alerts"
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: str = Field(index=True)  # the shipment owner's Clerk user
    kind: AlertKind = Field(sa_column=text_enum(AlertKind))
    shipment_id: int = Field(foreign_key="shipments.id", ondelete="CASCADE", index=True)
    # The alert outlives the task or message it was about.
    task_id: Optional[int] = Field(default=None, foreign_key="tasks.id", ondelete="SET NULL", index=True)
    message_id: Optional[int] = Field(default=None, foreign_key="messages_sent.id", ondelete="SET NULL", index=True)
    text: str
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))


# ---------- PO intake conversations (the history sidebar) ----------


class IntakeConversation(SQLModel, table=True):
    """One chat thread that takes one order from typed text to a shipment."""

    __tablename__ = "intake_conversations"
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: str = Field(index=True)  # Clerk user; conversations are private to them
    title: str = "New order"
    # Replace the whole list/dict to change them; in-place edits are not tracked.
    messages: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False))
    draft: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))  # the unsaved card
    # The chat outlives a deleted shipment; it just stops pointing at it.
    shipment_id: Optional[int] = Field(default=None, foreign_key="shipments.id", ondelete="SET NULL", index=True)
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(
        default_factory=now,
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": now},
    )


# ---------- Assistant chat ----------


class AssistantConversation(SQLModel, table=True):
    """One assistant chat. Its messages live in the LangGraph checkpointer under thread
    "assistant:{id}"; this row says whose it is, so a guessed id cannot open someone else's thread."""

    __tablename__ = "assistant_conversations"
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: str = Field(index=True)  # Clerk user; conversations are private to them
    title: str = "New chat"  # the first question, shortened
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(
        default_factory=now,
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"onupdate": now},
    )
