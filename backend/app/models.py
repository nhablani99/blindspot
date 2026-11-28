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

from sqlalchemy import Column, DateTime
from sqlalchemy import Enum as SAEnum
from sqlmodel import Field, SQLModel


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


# ---------- People & products ----------


class Contact(SQLModel, table=True):
    __tablename__ = "contacts"
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    email: str = Field(index=True)
    company: Optional[str] = None
    role: ContactRole = Field(sa_column=text_enum(ContactRole))
    department: Optional[str] = None  # for internal contacts: "marketing"


class Product(SQLModel, table=True):
    __tablename__ = "products"
    id: Optional[int] = Field(default=None, primary_key=True)
    sku: str = Field(unique=True, index=True)
    name: str
    stock_on_hand: int = 0
    daily_sales_rate: float = 0  # units sold per day (a rate, not money)
    next_promo_date: Optional[date] = None


# ---------- Orders ----------


class PurchaseOrder(SQLModel, table=True):
    __tablename__ = "purchase_orders"
    id: Optional[int] = Field(default=None, primary_key=True)
    po_number: str = Field(unique=True, index=True)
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
