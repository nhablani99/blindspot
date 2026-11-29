"""Tasks over HTTP: the Needs you list on Notifications, and marking a task done by hand."""

from datetime import UTC, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session

from app.auth import require_user
from app.db import get_session
from app.models import TaskStatus
from app.tasks.service import TaskNotOpen, mark_done, needs_you

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


class NeedsYouOut(BaseModel):
    task_id: int
    shipment_id: int
    po_number: str
    description: str
    due_at: datetime
    reason: Optional[str]
    escalated_at: Optional[datetime]
    link: str  # the shipment page, where the task is listed


class TaskDoneOut(BaseModel):
    task_id: int
    status: TaskStatus


# The current time; overridden in tests.
def get_now() -> datetime:
    return datetime.now(UTC)


# The caller's escalated tasks, oldest due first, each with why it needs them.
@router.get("/needs-you", response_model=list[NeedsYouOut])
def list_needs_you(user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> list[NeedsYouOut]:
    return [
        NeedsYouOut(
            task_id=item.task.id,
            shipment_id=item.task.shipment_id,
            po_number=item.po_number,
            description=item.task.description,
            due_at=item.task.due_at,
            reason=item.reason,
            escalated_at=item.escalated_at,
            link=f"/dashboard/shipments/{item.task.shipment_id}",
        )
        for item in needs_you(session, user_id)
    ]


# Close one of the caller's open tasks; another user's task is a 404, a closed one a 409.
@router.post("/{task_id}/done", response_model=TaskDoneOut)
def close_task(
    task_id: int,
    user_id: str = Depends(require_user),
    session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
) -> TaskDoneOut:
    try:
        task = mark_done(session, user_id, task_id, now=now)
    except TaskNotOpen:
        raise HTTPException(status.HTTP_409_CONFLICT, "This task is already done") from None
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return TaskDoneOut(task_id=task.id, status=task.status)
