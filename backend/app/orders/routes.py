"""GET /api/orders: every order of the signed-in user, shaped for the dashboard timeline."""

from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select

from app.auth import require_user
from app.db import get_session
from app.models import Contact, IntakeConversation, POItem, PurchaseOrder, Shipment, Task, TaskStatus

router = APIRouter(prefix="/api/orders", tags=["orders"])


class OrderTask(BaseModel):
    description: str
    party_name: Optional[str]
    due_at: datetime
    status: TaskStatus


class OrderRow(BaseModel):
    conversation_id: Optional[int]  # None for a PO confirmed outside a conversation
    stage: str  # "draft", or the shipment's status (booked, in_transit, ...)
    title: str
    po_number: Optional[str] = None
    supplier_name: Optional[str] = None
    units: Optional[int] = None
    expected_ready_date: Optional[date] = None
    tasks: list[OrderTask] = []


# Booked orders (soonest ready date first, undated last), then drafts (newest first).
# Four queries however many orders there are: orders, unit totals, tasks, conversations.
@router.get("", response_model=list[OrderRow])
def list_orders(user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> list[OrderRow]:
    booked = session.exec(
        select(PurchaseOrder, Shipment, Contact)
        .join(Shipment, Shipment.po_id == PurchaseOrder.id)
        .join(Contact, Contact.id == PurchaseOrder.supplier_id)
        .where(PurchaseOrder.user_id == user_id)
    ).all()
    conversations = session.exec(select(IntakeConversation).where(IntakeConversation.user_id == user_id)).all()

    po_ids = [po.id for po, _, _ in booked]
    shipment_ids = [s.id for _, s, _ in booked]
    units = (
        dict(session.exec(select(POItem.po_id, func.sum(POItem.quantity)).where(POItem.po_id.in_(po_ids)).group_by(POItem.po_id)).all())
        if po_ids
        else {}
    )
    tasks_by_shipment: dict[int, list[OrderTask]] = {}
    if shipment_ids:
        rows = session.exec(
            select(Task, Contact)
            .outerjoin(Contact, Task.party_id == Contact.id)
            .where(Task.shipment_id.in_(shipment_ids))
            .order_by(Task.due_at, Task.id)
        ).all()
        for task, party in rows:
            tasks_by_shipment.setdefault(task.shipment_id, []).append(
                OrderTask(
                    description=task.description,
                    party_name=(party.company or party.name) if party else None,
                    due_at=task.due_at,
                    status=task.status,
                )
            )

    conversation_by_shipment = {c.shipment_id: c.id for c in conversations if c.shipment_id}
    booked.sort(key=lambda r: (r[0].expected_ready_date is None, r[0].expected_ready_date or date.max, r[0].po_number))
    orders = [
        OrderRow(
            conversation_id=conversation_by_shipment.get(shipment.id),
            stage=shipment.status.value,
            title=po.po_number,
            po_number=po.po_number,
            supplier_name=supplier.company or supplier.name,
            units=units.get(po.id, 0),
            expected_ready_date=po.expected_ready_date,
            tasks=tasks_by_shipment.get(shipment.id, []),
        )
        for po, shipment, supplier in booked
    ]
    drafts = sorted((c for c in conversations if not c.shipment_id), key=lambda c: c.updated_at, reverse=True)
    orders += [OrderRow(conversation_id=c.id, stage="draft", title=c.title) for c in drafts]
    return orders
