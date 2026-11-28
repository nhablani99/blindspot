"""GET /api/emails/{id}: one email from the signed-in user's inbox, as the source behind a notification."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session, select

from app.auth import require_user
from app.db import get_session
from app.models import Attachment, Email

router = APIRouter(prefix="/api/emails", tags=["emails"])


class EmailDetail(BaseModel):
    id: int
    from_address: str
    subject: str
    body: str
    folder: str
    received_at: datetime
    attachments: list[str]  # filenames; the files themselves are not sent


# The email with its attachment names; 404 when it is missing or in someone else's inbox.
@router.get("/{email_id}", response_model=EmailDetail)
def get_email(email_id: int, user_id: str = Depends(require_user), session: Session = Depends(get_session)) -> EmailDetail:
    email = session.exec(select(Email).where(Email.id == email_id, Email.user_id == user_id)).first()
    if email is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Email not found")
    filenames = session.exec(select(Attachment.filename).where(Attachment.email_id == email.id).order_by(Attachment.id)).all()
    return EmailDetail(
        id=email.id,
        from_address=email.from_address,
        subject=email.subject,
        body=email.body,
        folder=email.folder,
        received_at=email.received_at,
        attachments=list(filenames),
    )
