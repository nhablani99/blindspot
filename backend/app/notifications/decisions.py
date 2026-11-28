"""Accepting or rejecting an update: the database writes behind a review decision.

Used by the graph's apply_decision node, and by the decision route directly when an update has no
paused thread. Changes are staged on the session; the caller commits.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import func
from sqlmodel import Session, select

from app.agents.memory import complete_tasks_for_update
from app.models import Email, ReviewStatus, Shipment, TimelineEvent, Update
from app.notifications.review import CHANGE_EVENTS, apply_update

Decision = Literal["accept", "reject"]


@dataclass
class Review:
    status: Literal["accepted", "rejected"]
    applied: dict[str, str] = field(default_factory=dict)  # field -> new value on the shipment
    conflicts: list[dict[str, str]] = field(default_factory=list)  # {field, kept, ignored}


# Accept: apply the update to its shipment and record the fact on the timeline.
def accept_update(session: Session, update: Update) -> Review:
    email = session.get(Email, update.email_id)
    shipment = session.get(Shipment, update.shipment_id)
    # The newest change already accepted for this shipment; an older one may not undo it.
    last_change = session.exec(
        select(func.max(TimelineEvent.occurred_at)).where(
            TimelineEvent.shipment_id == shipment.id, TimelineEvent.event_type.in_(CHANGE_EVENTS)
        )
    ).one()
    authoritative = update.event_type in CHANGE_EVENTS and (last_change is None or email.received_at >= last_change)
    applied = apply_update(shipment, update.event_type, update.extracted, authoritative=authoritative)
    update.status, update.reviewed_at = ReviewStatus.accepted, datetime.now(UTC)
    session.add_all(
        [
            shipment,
            update,
            TimelineEvent(
                shipment_id=shipment.id,
                update_id=update.id,
                event_type=update.event_type,
                description=update.summary,
                occurred_at=email.received_at,
            ),
        ]
    )
    # An accepted fact can fulfil a task the memory agent was waiting on (e.g. pickup_confirmed).
    complete_tasks_for_update(session, update)
    return Review("accepted", applied.changes, applied.conflicts)


# Reject: close the update without touching the shipment.
def reject_update(session: Session, update: Update) -> Review:
    update.status, update.reviewed_at = ReviewStatus.rejected, datetime.now(UTC)
    session.add(update)
    return Review("rejected")


# Carry out a decision on a pending update.
def decide(session: Session, update: Update, decision: Decision) -> Review:
    return accept_update(session, update) if decision == "accept" else reject_update(session, update)
