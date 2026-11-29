"""Task memory: overdue tasks, automatic reminders, escalation, and closing tasks from accepted updates.

The rules (evaluate_reminder) are plain code over plain facts. Each outcome is one of:
    Send      every rule holds: email the contact with an approved template
    Wait      reminded less than 24 hours ago: try again on a later run
    Escalate  something only the user can fix (automation off, no contact, a contact not on this
              shipment, no approved template), or 3 reminders went unanswered

A send Resend refuses outright (an unverified sender, say) also escalates, with Resend's reason:
retrying it every 5 minutes would fail the same way while the user never hears about it.

"3 unanswered" means the job escalates when it would otherwise send a 4th: the contact gets a full
day to answer the 3rd.

No double-sends. Each task is followed up in its own transaction holding its row lock (FOR UPDATE
SKIP LOCKED, so a second worker skips it instead of waiting): the rules are re-checked under the
lock, and the send, the messages_sent row, reminder_count, last_contacted_at and the alert commit
together. An email cannot be rolled back, so the send also carries an idempotency key per task and
reminder number (app/agents/mailer.py), which covers a crash between sending and committing.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional, Union

from sqlalchemy import func
from sqlmodel import Session, select

from app.agents.mailer import MailError, Mailer, MailRejected
from app.agents.templates import OpeningPolisher, render_reminder, template_for
from app.models import (
    Alert,
    AlertKind,
    ChannelPost,
    Contact,
    Email,
    MessageSent,
    PurchaseOrder,
    Shipment,
    Task,
    TaskStatus,
    Update,
)

logger = logging.getLogger(__name__)

MAX_REMINDERS = 3
REMINDER_GAP = timedelta(hours=24)
CHANNEL_ACK_WINDOW = timedelta(hours=4)
OPEN_STATUSES = (TaskStatus.waiting, TaskStatus.overdue, TaskStatus.escalated)

# Why a task was escalated.
AUTO_FOLLOWUP_OFF = "auto_followup_off"
NO_PARTY = "no_party"
PARTY_NOT_ON_SHIPMENT = "party_not_on_shipment"
NO_TEMPLATE = "no_template"
UNANSWERED = "unanswered"

REASON_TEXT = {
    AUTO_FOLLOWUP_OFF: "automatic follow-up is off for this task",
    NO_PARTY: "nobody is assigned to it",
    PARTY_NOT_ON_SHIPMENT: "the contact is not linked to this shipment",
    NO_TEMPLATE: "there is no approved reminder template for it",
    UNANSWERED: f"no reply after {MAX_REMINDERS} reminders",
}


# ---------- The rules (pure) ----------


@dataclass(frozen=True)
class ReminderFacts:
    auto_followup: bool
    party_id: Optional[int]
    party_on_shipment: bool
    has_template: bool
    reminder_count: int
    last_contacted_at: Optional[datetime]


@dataclass(frozen=True)
class Send:
    pass


@dataclass(frozen=True)
class Wait:
    until: datetime


@dataclass(frozen=True)
class Escalate:
    reasons: tuple[str, ...]


Verdict = Union[Send, Wait, Escalate]


# What to do about one overdue task, from its facts alone.
def evaluate_reminder(facts: ReminderFacts, now: datetime) -> Verdict:
    reasons = []
    if not facts.auto_followup:
        reasons.append(AUTO_FOLLOWUP_OFF)
    if facts.party_id is None:
        reasons.append(NO_PARTY)
    elif not facts.party_on_shipment:
        reasons.append(PARTY_NOT_ON_SHIPMENT)
    if not facts.has_template:
        reasons.append(NO_TEMPLATE)
    if reasons:
        return Escalate(tuple(reasons))
    if facts.last_contacted_at is not None and now - facts.last_contacted_at < REMINDER_GAP:
        return Wait(facts.last_contacted_at + REMINDER_GAP)
    if facts.reminder_count >= MAX_REMINDERS:
        return Escalate((UNANSWERED,))
    return Send()


# ---------- Database ----------


@dataclass
class MemoryRunResult:
    marked_overdue: int = 0
    sent: int = 0
    escalated: int = 0
    waiting: int = 0
    failed: int = 0  # not sent this run (no mail key, or Resend refused); retried next run
    channel_reminders: int = 0
    task_ids_sent: list[int] = field(default_factory=list)


# Limit a query over tasks (or anything joined to Shipment) to one owner's shipments, when given.
def _scoped(query, owner_user_id: Optional[str]):
    if owner_user_id is None:
        return query
    return query.join(PurchaseOrder, PurchaseOrder.id == Shipment.po_id).where(PurchaseOrder.user_id == owner_user_id)


# Whether the contact is linked to the shipment: its PO's supplier, or the sender of an email linked to it.
def party_on_shipment(session: Session, shipment: Shipment, po: PurchaseOrder, contact: Contact) -> bool:
    if contact.id == po.supplier_id:
        return True
    sent_one = session.exec(
        select(Email.id)
        .where(Email.shipment_id == shipment.id, func.lower(Email.from_address) == contact.email.lower())
        .limit(1)
    ).first()
    return sent_one is not None


# The contact as an alert names them: "Li Wei (Yantian Cookware)".
def _who(contact: Contact) -> str:
    return f"{contact.name} ({contact.company})" if contact.company and contact.company != contact.name else contact.name


# Move every waiting task past its due time to overdue; returns how many moved.
def mark_overdue(session: Session, *, now: datetime, owner_user_id: Optional[str] = None) -> int:
    query = select(Task).join(Shipment, Shipment.id == Task.shipment_id).where(Task.status == TaskStatus.waiting, Task.due_at < now)
    tasks = session.exec(_scoped(query, owner_user_id).with_for_update(of=Task, skip_locked=True)).all()
    for task in tasks:
        task.status = TaskStatus.overdue
        session.add(task)
    session.commit()
    if tasks:
        logger.info("memory_marked_overdue task_ids=%s", [t.id for t in tasks])
    return len(tasks)


# Escalate the locked task to the user, with why. The caller commits.
def _escalate(session: Session, task: Task, po: PurchaseOrder, reasons: tuple[str, ...]) -> None:
    task.status = TaskStatus.escalated
    why = "; ".join(REASON_TEXT[r] for r in reasons)
    session.add_all(
        [
            task,
            Alert(
                user_id=po.user_id,
                kind=AlertKind.escalated,
                shipment_id=task.shipment_id,
                task_id=task.id,
                text=f"{task.description} for {po.po_number} needs you: {why}.",
            ),
        ]
    )
    logger.info("memory_task_escalated task_id=%s shipment_id=%s reasons=%s", task.id, task.shipment_id, list(reasons))


# Escalate the locked task because Resend refused its reminder. The caller commits.
def _escalate_rejected(session: Session, task: Task, po: PurchaseOrder, contact: Contact, reason: str) -> None:
    task.status = TaskStatus.escalated
    session.add_all(
        [
            task,
            Alert(
                user_id=po.user_id,
                kind=AlertKind.escalated,
                shipment_id=task.shipment_id,
                task_id=task.id,
                text=f"Couldn't email {_who(contact)} about {task.description} for {po.po_number}: {reason.rstrip('.')}.",
            ),
        ]
    )
    logger.warning("memory_reminder_rejected task_id=%s shipment_id=%s reason=%s", task.id, task.shipment_id, reason)


# Send the locked task's reminder and record it; returns "sent", "escalated" or "failed". Commits or rolls back.
def _send_reminder(
    session: Session,
    task: Task,
    shipment: Shipment,
    po: PurchaseOrder,
    contact: Contact,
    *,
    mailer: Optional[Mailer],
    polisher: OpeningPolisher,
    now: datetime,
) -> str:
    if mailer is None:
        session.rollback()
        logger.warning("memory_reminder_not_sent reason=mail_not_configured task_id=%s", task.id)
        return "failed"
    kind = template_for(task.completes_on)
    email = render_reminder(
        kind,
        contact_name=contact.name,
        task_description=task.description,
        po_number=po.po_number,
        container_no=shipment.container_no,
        opening=polisher(contact.name, kind),
    )
    number = task.reminder_count + 1
    key = f"blindspot-task-{task.id}-reminder-{number}"
    try:
        provider_id = mailer(to=contact.email, subject=email.subject, body=email.body, idempotency_key=key)
    except MailRejected as e:
        # Still holding the task's lock: escalate it in the same transaction, recording no send.
        _escalate_rejected(session, task, po, contact, e.reason)
        session.commit()
        return "escalated"
    except MailError as e:
        session.rollback()
        logger.error("memory_reminder_failed task_id=%s reminder=%s error=%s", task.id, number, e)
        return "failed"

    message = MessageSent(
        shipment_id=shipment.id,
        recipient_id=contact.id,
        task_id=task.id,
        subject=email.subject,
        body=email.body,
        auto_sent=True,
        status="sent",
        sent_at=now,
    )
    task.reminder_count, task.last_contacted_at = number, now
    session.add_all([task, message])
    session.flush()  # the message id goes on the alert
    session.add(
        Alert(
            user_id=po.user_id,
            kind=AlertKind.reminder_sent,
            shipment_id=shipment.id,
            task_id=task.id,
            message_id=message.id,
            text=f"Sent a reminder to {_who(contact)} about {task.description} for {po.po_number}.",
        )
    )
    session.commit()
    logger.info(
        "memory_reminder_sent task_id=%s shipment_id=%s message_id=%s reminder=%s provider_id=%s",
        task.id, shipment.id, message.id, number, provider_id,
    )
    return "sent"


# Follow up one overdue task in its own transaction; returns "sent", "waiting", "escalated", "failed" or "skipped".
def follow_up_task(session: Session, task_id: int, *, mailer: Optional[Mailer], polisher: OpeningPolisher, now: datetime) -> str:
    # Re-read under the lock: another run may have just reminded it, or an accept may have closed it.
    task = session.exec(
        select(Task).where(Task.id == task_id, Task.status == TaskStatus.overdue).with_for_update(skip_locked=True)
    ).first()
    if task is None:
        session.rollback()
        return "skipped"
    shipment = session.get(Shipment, task.shipment_id)
    po = session.get(PurchaseOrder, shipment.po_id)
    contact = session.get(Contact, task.party_id) if task.party_id is not None else None
    facts = ReminderFacts(
        auto_followup=task.auto_followup,
        party_id=task.party_id,
        party_on_shipment=contact is not None and party_on_shipment(session, shipment, po, contact),
        has_template=template_for(task.completes_on) is not None,
        reminder_count=task.reminder_count,
        last_contacted_at=task.last_contacted_at,
    )
    verdict = evaluate_reminder(facts, now)
    if isinstance(verdict, Wait):
        session.rollback()
        return "waiting"
    if isinstance(verdict, Escalate):
        _escalate(session, task, po, verdict.reasons)
        session.commit()
        return "escalated"
    return _send_reminder(session, task, shipment, po, contact, mailer=mailer, polisher=polisher, now=now)


# Mark unacknowledged channel posts older than 4 hours as reminded (once each); the live stream
# shows the reminder to everyone who can read the post. Returns how many were reminded.
def remind_channels(session: Session, *, now: datetime, owner_user_id: Optional[str] = None) -> int:
    query = (
        select(ChannelPost)
        .join(Shipment, Shipment.id == ChannelPost.shipment_id)
        .where(
            ChannelPost.acknowledged_at.is_(None),
            ChannelPost.reminded_at.is_(None),
            ChannelPost.posted_at <= now - CHANNEL_ACK_WINDOW,
        )
    )
    posts = session.exec(_scoped(query, owner_user_id).with_for_update(of=ChannelPost, skip_locked=True)).all()
    for post in posts:
        post.reminded_at = now
        session.add(post)
    session.commit()
    if posts:
        logger.info("memory_channel_reminders post_ids=%s", [p.id for p in posts])
    return len(posts)


# One pass of the memory agent: mark overdue tasks, follow each one up, remind quiet channels.
# owner_user_id limits it to one account (the manual run); the scheduler passes None for everyone.
def check_overdue_tasks(
    session: Session,
    *,
    mailer: Optional[Mailer],
    polisher: OpeningPolisher,
    now: datetime,
    owner_user_id: Optional[str] = None,
) -> MemoryRunResult:
    result = MemoryRunResult(marked_overdue=mark_overdue(session, now=now, owner_user_id=owner_user_id))
    query = select(Task.id).join(Shipment, Shipment.id == Task.shipment_id).where(Task.status == TaskStatus.overdue).order_by(Task.id)
    task_ids = session.exec(_scoped(query, owner_user_id)).all()
    session.rollback()  # end the read; each task gets its own transaction
    for task_id in task_ids:
        outcome = follow_up_task(session, task_id, mailer=mailer, polisher=polisher, now=now)
        if outcome == "sent":
            result.sent += 1
            result.task_ids_sent.append(task_id)
        elif outcome == "waiting":
            result.waiting += 1
        elif outcome == "escalated":
            result.escalated += 1
        elif outcome == "failed":
            result.failed += 1
    result.channel_reminders = remind_channels(session, now=now, owner_user_id=owner_user_id)
    logger.info(
        "memory_run owner=%s overdue=%d sent=%d escalated=%d waiting=%d failed=%d channel_reminders=%d",
        owner_user_id or "*", result.marked_overdue, result.sent, result.escalated, result.waiting, result.failed,
        result.channel_reminders,
    )
    return result


# ---------- Closing tasks from accepted updates ----------


# Mark the shipment's open tasks fulfilled by this accepted update done. When more than one open task
# waits on the same event (two documents, say), the update cannot say which arrived: close none and
# tell the user. Changes are staged on the session; the caller commits with the accept.
def complete_tasks_for_update(session: Session, update: Update) -> list[Task]:
    if update.shipment_id is None:
        return []
    tasks = session.exec(
        select(Task)
        .where(Task.shipment_id == update.shipment_id, Task.completes_on == update.event_type, Task.status.in_(OPEN_STATUSES))
        .order_by(Task.id)
        .with_for_update()
    ).all()
    if not tasks:
        return []
    if len(tasks) > 1:
        po = session.exec(
            select(PurchaseOrder).join(Shipment, Shipment.po_id == PurchaseOrder.id).where(Shipment.id == update.shipment_id)
        ).one()
        names = ", ".join(t.description for t in tasks)
        session.add(
            Alert(
                user_id=po.user_id,
                kind=AlertKind.task_ambiguous,
                shipment_id=update.shipment_id,
                text=f"An update for {po.po_number} could close more than one open task ({names}), so none were closed. Check which one it was.",
            )
        )
        logger.info("memory_task_ambiguous update_id=%s task_ids=%s", update.id, [t.id for t in tasks])
        return []
    [task] = tasks
    task.status = TaskStatus.done
    session.add(task)
    logger.info("memory_task_done task_id=%s update_id=%s event=%s", task.id, update.id, update.event_type.value)
    return [task]


# The alerts for a user newer than `after_id`, oldest first (the live stream's alert source).
def alerts_after(session: Session, user_id: str, *, after_id: int) -> list[Alert]:
    return list(session.exec(select(Alert).where(Alert.user_id == user_id, Alert.id > after_id).order_by(Alert.id)))


# Where a stream's alerts start: just below this user's `keep`-th newest alert, or 0 if they have fewer.
# Replaying recent alerts on every connect means an escalation written while no page was open (or
# between a stream ending and the page reconnecting) still reaches the user; the page drops repeats by id.
def recent_alerts_floor(session: Session, user_id: str, *, keep: int = 20) -> int:
    ids = session.exec(
        select(Alert.id).where(Alert.user_id == user_id).order_by(Alert.id.desc()).limit(keep)
    ).all()
    return ids[-1] - 1 if len(ids) == keep else 0
