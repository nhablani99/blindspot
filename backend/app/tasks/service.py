"""Escalated tasks as the user's to-do list, and closing a task by hand.

An escalated task otherwise leaves that state only when an accepted email update completes it, and a
task with no `completes_on` never does; marking it done here is how the user closes the loop after
handling it another way (a phone call, a portal).
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import func
from sqlmodel import Session, select

from app.models import Alert, AlertKind, EventType, PurchaseOrder, Shipment, Task, TaskStatus, TimelineEvent

logger = logging.getLogger(__name__)

OPEN_STATUSES = (TaskStatus.waiting, TaskStatus.overdue, TaskStatus.escalated)


@dataclass(frozen=True)
class NeedsYou:
    task: Task
    po_number: str
    reason: Optional[str]  # the newest escalation alert's text; None when escalated without one
    escalated_at: Optional[datetime]


class TaskNotOpen(Exception):
    """The task exists for this user but is already done."""


# The user's escalated tasks, oldest due first, each with why it was escalated.
def needs_you(session: Session, user_id: str) -> list[NeedsYou]:
    newest = (
        select(Alert.task_id, func.max(Alert.id).label("alert_id"))
        .where(Alert.user_id == user_id, Alert.kind == AlertKind.escalated, Alert.task_id.is_not(None))
        .group_by(Alert.task_id)
        .subquery()
    )
    rows = session.exec(
        select(Task, PurchaseOrder.po_number, Alert.text, Alert.created_at)
        .join(Shipment, Shipment.id == Task.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .outerjoin(newest, newest.c.task_id == Task.id)
        .outerjoin(Alert, Alert.id == newest.c.alert_id)
        .where(PurchaseOrder.user_id == user_id, Task.status == TaskStatus.escalated)
        .order_by(Task.due_at, Task.id)
    ).all()
    return [NeedsYou(task, po_number, reason, at) for task, po_number, reason, at in rows]


# Close one of the user's open tasks by hand; None when it is not theirs (or does not exist).
# The task row is locked so a reminder run cannot email about it while it is being closed.
def mark_done(session: Session, user_id: str, task_id: int, *, now: datetime) -> Optional[Task]:
    row = session.exec(
        select(Task, Shipment)
        .join(Shipment, Shipment.id == Task.shipment_id)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id)
        .where(Task.id == task_id, PurchaseOrder.user_id == user_id)
        .with_for_update(of=Task)
    ).first()
    if row is None:
        return None
    task, shipment = row
    if task.status not in OPEN_STATUSES:
        raise TaskNotOpen(task_id)
    previous = task.status
    task.status = TaskStatus.done
    shipment.updated_at = now  # other open pages refresh this shipment from the live stream
    session.add_all(
        [
            task,
            shipment,
            TimelineEvent(
                shipment_id=shipment.id,
                event_type=EventType.other,
                description=f"{task.description} marked done by you",
                occurred_at=now,
            ),
        ]
    )
    session.commit()
    logger.info("task_marked_done user_id=%s task_id=%s shipment_id=%s was=%s", user_id, task.id, shipment.id, previous.value)
    return task
