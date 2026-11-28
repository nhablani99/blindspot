"""The live tracking view: the signed-in user's shipments, and one shipment with its timeline and open tasks."""

from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session, select

from app.auth import require_user
from app.db import get_session
from app.models import (
    Contact,
    EventType,
    POItem,
    Product,
    PurchaseOrder,
    Shipment,
    ShipmentStatus,
    Task,
    TaskStatus,
    TimelineEvent,
    Update,
)

router = APIRouter(prefix="/api/shipments", tags=["shipments"])

OPEN_TASKS = (TaskStatus.waiting, TaskStatus.overdue, TaskStatus.escalated)


class ShipmentCard(BaseModel):
    id: int
    po_number: str
    product: Optional[str]  # the PO line with the most units; None while the PO has no lines
    more_products: int  # how many other lines the PO has
    status: ShipmentStatus
    current_eta: Optional[date]


class ShipmentItem(BaseModel):
    name: str
    quantity: int


class TimelineEntry(BaseModel):
    id: int
    event_type: EventType
    description: str
    occurred_at: datetime
    email_id: Optional[int]  # the email the fact came from; None once its update is gone


class OpenTask(BaseModel):
    id: int
    description: str
    party_name: Optional[str]
    due_at: datetime
    status: TaskStatus


class ShipmentDetail(BaseModel):
    id: int
    po_number: str
    supplier_name: str
    status: ShipmentStatus
    current_eta: Optional[date]
    last_free_day: Optional[date]
    vessel: Optional[str]
    container_no: Optional[str]
    booking_no: Optional[str]
    bl_no: Optional[str]
    updated_at: datetime
    items: list[ShipmentItem]
    timeline_events: list[TimelineEntry]  # newest first
    tasks: list[OpenTask]  # open only, soonest due first


# Every PO's lines as (name, quantity), largest first, for the given POs.
def _lines_by_po(session: Session, po_ids: list[int]) -> dict[int, list[ShipmentItem]]:
    if not po_ids:
        return {}
    rows = session.exec(
        select(POItem.po_id, Product.name, POItem.quantity)
        .join(Product, Product.id == POItem.product_id)
        .where(POItem.po_id.in_(po_ids))
        .order_by(POItem.po_id, POItem.quantity.desc(), POItem.id)
    ).all()
    lines: dict[int, list[ShipmentItem]] = {}
    for po_id, name, quantity in rows:
        lines.setdefault(po_id, []).append(ShipmentItem(name=name, quantity=quantity))
    return lines


# The user's shipments as cards: soonest ETA first, undated last, ties by PO number. Two queries.
@router.get("", response_model=list[ShipmentCard])
def list_shipments(user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> list[ShipmentCard]:
    rows = session.exec(
        select(Shipment, PurchaseOrder).join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id).where(PurchaseOrder.user_id == user_id)
    ).all()
    lines = _lines_by_po(session, [po.id for _, po in rows])
    rows = sorted(rows, key=lambda r: (r[0].current_eta is None, r[0].current_eta or date.max, r[1].po_number))
    cards = []
    for shipment, po in rows:
        po_lines = lines.get(po.id, [])
        cards.append(
            ShipmentCard(
                id=shipment.id,
                po_number=po.po_number,
                product=po_lines[0].name if po_lines else None,
                more_products=max(0, len(po_lines) - 1),
                status=shipment.status,
                current_eta=shipment.current_eta,
            )
        )
    return cards


# One shipment with its facts, timeline (newest first, with source emails) and open tasks; 404 when
# it is missing or someone else's.
@router.get("/{shipment_id}", response_model=ShipmentDetail)
def get_shipment(shipment_id: int, user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> ShipmentDetail:
    row = session.exec(
        select(Shipment, PurchaseOrder, Contact)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .join(Contact, Contact.id == PurchaseOrder.supplier_id)
        .where(Shipment.id == shipment_id, PurchaseOrder.user_id == user_id)
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Shipment not found")
    shipment, po, supplier = row

    events = session.exec(
        select(TimelineEvent, Update.email_id)
        .outerjoin(Update, Update.id == TimelineEvent.update_id)
        .where(TimelineEvent.shipment_id == shipment.id)
        .order_by(TimelineEvent.occurred_at.desc(), TimelineEvent.id.desc())
    ).all()
    tasks = session.exec(
        select(Task, Contact)
        .outerjoin(Contact, Contact.id == Task.party_id)
        .where(Task.shipment_id == shipment.id, Task.status.in_(OPEN_TASKS))
        .order_by(Task.due_at, Task.id)
    ).all()

    return ShipmentDetail(
        id=shipment.id,
        po_number=po.po_number,
        supplier_name=supplier.company or supplier.name,
        status=shipment.status,
        current_eta=shipment.current_eta,
        last_free_day=shipment.last_free_day,
        vessel=shipment.vessel,
        container_no=shipment.container_no,
        booking_no=shipment.booking_no,
        bl_no=shipment.bl_no,
        updated_at=shipment.updated_at,
        items=_lines_by_po(session, [po.id]).get(po.id, []),
        timeline_events=[
            TimelineEntry(id=e.id, event_type=e.event_type, description=e.description, occurred_at=e.occurred_at, email_id=email_id)
            for e, email_id in events
        ],
        tasks=[
            OpenTask(
                id=t.id,
                description=t.description,
                party_name=(party.company or party.name) if party else None,
                due_at=t.due_at,
                status=t.status,
            )
            for t, party in tasks
        ],
    )
