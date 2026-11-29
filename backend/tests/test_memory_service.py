"""check_overdue_tasks against the test database, with Resend replaced by a stub mailer.

Seeds are committed before each run, as real tasks exist long before the job looks at them: the
memory agent commits (or rolls back) once per task. The test's outer transaction still discards it all.
"""

import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from app.agents.mailer import MailError, MailRejected
from app.agents.memory import check_overdue_tasks
from app.agents.templates import PlainOpeningPolisher
from app.models import (
    Alert,
    AlertKind,
    Contact,
    ContactRole,
    EventType,
    MessageSent,
    PurchaseOrder,
    Shipment,
    Task,
    TaskStatus,
)
from tests.test_intake_graph import seed_email, seed_shipment

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


class StubMailer:
    """Records every email instead of sending it; raises `error` when given."""

    def __init__(self, error: Exception | None = None):
        self.sent: list[dict] = []
        self.error = error

    # Record the email (or raise) and return a fake Resend id.
    def __call__(self, *, to: str, subject: str, body: str, idempotency_key: str) -> str:
        if self.error:
            raise self.error
        self.sent.append({"to": to, "subject": subject, "body": body, "key": idempotency_key})
        return f"re_{len(self.sent)}"


# An overdue-by-an-hour task on a new PO-1042 shipment, waiting on the PO's supplier by default.
def seed_task(db, *, user_id="user_a", po_number="PO-1042", party="supplier", **fields) -> Task:
    shipment = seed_shipment(db, po_number=po_number, user_id=user_id)
    po = db.get(PurchaseOrder, shipment.po_id)
    party_id = {"supplier": po.supplier_id, "none": None}.get(party, party)
    values = {"description": "Pickup confirmation", "due_at": NOW - timedelta(hours=1), "completes_on": EventType.pickup_confirmed}
    task = Task(shipment_id=shipment.id, party_id=party_id, **{**values, **fields})
    db.add(task)
    db.commit()
    return task


# One run of the memory agent at `now`.
def run(db, mailer, now=NOW, **kwargs):
    return check_overdue_tasks(db, mailer=mailer, polisher=PlainOpeningPolisher(), now=now, **kwargs)


# The task's alerts and logged messages.
def alerts(db, task) -> list[Alert]:
    return db.exec(select(Alert).where(Alert.task_id == task.id).order_by(Alert.id)).all()


# The task's logged messages.
def messages(db, task) -> list[MessageSent]:
    return db.exec(select(MessageSent).where(MessageSent.task_id == task.id).order_by(MessageSent.id)).all()


# ---------- Overdue ----------


# A waiting task past due becomes overdue; one not yet due stays waiting; a done one is left alone.
def test_marks_only_waiting_tasks_past_due_as_overdue(db):
    late = seed_task(db, po_number="PO-1", auto_followup=False)
    early = seed_task(db, po_number="PO-2", due_at=NOW + timedelta(hours=1))
    done = seed_task(db, po_number="PO-3", status=TaskStatus.done)
    result = run(db, StubMailer())
    for t in (late, early, done):
        db.refresh(t)
    assert result.marked_overdue == 1
    assert (early.status, done.status) == (TaskStatus.waiting, TaskStatus.done)
    assert late.status == TaskStatus.escalated  # overdue, then auto_followup off escalates it


# ---------- Sending ----------


# An overdue task meeting every rule is emailed, logged as auto-sent, counted and announced.
def test_sends_logs_and_announces_a_reminder(db):
    task = seed_task(db)
    mailer = StubMailer()
    result = run(db, mailer)

    assert (result.sent, result.task_ids_sent) == (1, [task.id])
    [email] = mailer.sent
    assert email["to"] == "PO-1042@yantian.example"
    assert email["subject"] == "Reminder: Pickup confirmation for PO-1042"
    assert email["key"] == f"blindspot-task-{task.id}-reminder-1"
    assert "We are still waiting on the pickup confirmation for PO-1042. Could you please confirm it?" in email["body"]

    [message] = messages(db, task)
    assert (message.auto_sent, message.status, message.sent_at, message.recipient_id, message.department) == (
        True, "sent", NOW, task.party_id, None,
    )
    assert message.body == email["body"]

    db.refresh(task)
    assert (task.status, task.reminder_count, task.last_contacted_at) == (TaskStatus.overdue, 1, NOW)

    [alert] = alerts(db, task)
    assert (alert.kind, alert.user_id, alert.shipment_id, alert.message_id) == (AlertKind.reminder_sent, "user_a", task.shipment_id, message.id)
    assert alert.text == "Sent a reminder to Li Wei (Yantian Cookware) about Pickup confirmation for PO-1042."


# A contact who emailed about this shipment counts as linked to it (address case ignored).
def test_contact_who_emailed_about_the_shipment_is_reminded(db):
    trucker = Contact(user_id="user_a", name="Sam Ortiz", email="dispatch@trucks.example", company="Ortiz Trucking", role=ContactRole.trucker)
    db.add(trucker)
    db.flush()
    task = seed_task(db, party=trucker.id)
    email = seed_email(db, "Pickup booked")
    email.from_address, email.shipment_id = "Dispatch@Trucks.example", task.shipment_id
    db.add(email)
    db.commit()
    mailer = StubMailer()
    assert run(db, mailer).sent == 1
    assert mailer.sent[0]["to"] == "dispatch@trucks.example"


# ---------- No double-sends ----------


# A second run the same day sends nothing more: the task waits out its 24 hours.
def test_second_run_the_same_day_does_not_resend(db):
    task = seed_task(db)
    mailer = StubMailer()
    run(db, mailer)
    result = run(db, mailer, now=NOW + timedelta(minutes=5))
    assert (result.sent, result.waiting) == (0, 1)
    assert len(mailer.sent) == 1 and len(messages(db, task)) == 1


# A day later the next reminder goes, under a new idempotency key.
def test_next_day_sends_the_next_reminder(db):
    task = seed_task(db)
    mailer = StubMailer()
    run(db, mailer)
    run(db, mailer, now=NOW + DAY)
    assert [e["key"] for e in mailer.sent] == [f"blindspot-task-{task.id}-reminder-1", f"blindspot-task-{task.id}-reminder-2"]
    db.refresh(task)
    assert (task.reminder_count, task.last_contacted_at) == (2, NOW + DAY)


@pytest.fixture
def committed(engine: Engine):
    """Rows committed for real (concurrent sessions cannot see a rolled-back test's data); deleted after."""
    shipment_ids: list[int] = []
    yield shipment_ids
    with Session(engine) as session:
        for shipment_id in shipment_ids:
            shipment = session.get(Shipment, shipment_id)
            po = session.get(PurchaseOrder, shipment.po_id)
            supplier = session.get(Contact, po.supplier_id)
            session.delete(shipment)  # tasks, messages and alerts go with it (ON DELETE CASCADE)
            session.flush()
            session.delete(po)
            session.flush()
            session.delete(supplier)
        session.commit()


# Two runs at once (two workers' schedulers): the first holds the task while it sends, the second
# skips it, and exactly one reminder goes out.
def test_concurrent_runs_send_once(engine, committed):
    with Session(engine) as setup:
        task = seed_task(setup, po_number="PO-CONCURRENT")
        task_id, shipment_id = task.id, task.shipment_id
    committed.append(shipment_id)

    entered, release = threading.Event(), threading.Event()

    class SlowMailer(StubMailer):
        """Holds the first send open until the other run has finished."""

        # Signal that the send started, then wait for the go-ahead.
        def __call__(self, **kwargs) -> str:
            entered.set()
            assert release.wait(timeout=10)
            return super().__call__(**kwargs)

    slow, other = SlowMailer(), StubMailer()
    results = {}

    # The first run, in its own thread and session.
    def first():
        with Session(engine) as session:
            results["first"] = run(session, slow)

    thread = threading.Thread(target=first)
    thread.start()
    try:
        assert entered.wait(timeout=10)
        with Session(engine) as session:
            results["second"] = run(session, other)
    finally:
        release.set()
        thread.join(timeout=10)

    assert (results["first"].sent, results["second"].sent) == (1, 0)
    assert len(slow.sent) == 1 and other.sent == []
    with Session(engine) as session:
        assert session.get(Task, task_id).reminder_count == 1
        assert len(session.exec(select(MessageSent).where(MessageSent.task_id == task_id)).all()) == 1


# A failed send writes nothing (no log row, no count, no alert) and is retried on the next run.
def test_failed_send_records_nothing_and_retries(db):
    task = seed_task(db)
    result = run(db, StubMailer(error=MailError("Resend returned 500")))
    db.refresh(task)
    assert (result.sent, result.failed) == (0, 1)
    assert (task.reminder_count, task.last_contacted_at, messages(db, task), alerts(db, task)) == (0, None, [], [])

    mailer = StubMailer()
    assert run(db, mailer, now=NOW + timedelta(minutes=5)).sent == 1
    assert mailer.sent[0]["key"] == f"blindspot-task-{task.id}-reminder-1"  # same key: Resend dedupes


# Resend refusing the email (here: an unverified sender) escalates the task with Resend's reason,
# records no send, and is not retried every 5 minutes.
def test_rejected_send_escalates_with_the_reason(db):
    task = seed_task(db)
    reason = "Resend refused it: You can only send testing emails to your own email address."
    mailer = StubMailer(error=MailRejected(reason))
    result = run(db, mailer)
    db.refresh(task)
    assert (result.sent, result.escalated, result.failed) == (0, 1, 0)
    assert (task.status, task.reminder_count, task.last_contacted_at, messages(db, task)) == (TaskStatus.escalated, 0, None, [])
    [alert] = alerts(db, task)
    assert (alert.kind, alert.message_id) == (AlertKind.escalated, None)
    assert alert.text == f"Couldn't email Li Wei (Yantian Cookware) about Pickup confirmation for PO-1042: {reason}"  # one full stop
    assert run(db, mailer, now=NOW + DAY).escalated == 0  # not looked at again


# Without a Resend key nothing is sent, and nothing is logged as sent.
def test_without_a_mailer_nothing_is_sent_or_logged(db):
    task = seed_task(db)
    result = run(db, None)
    db.refresh(task)
    assert (result.sent, result.failed) == (0, 1)
    assert (task.status, task.reminder_count, messages(db, task)) == (TaskStatus.overdue, 0, [])


# ---------- Escalation ----------


# Each rule only the user can fix escalates the task with an alert saying why, and sends nothing.
@pytest.mark.parametrize(
    "fields, why",
    [
        ({"auto_followup": False}, "automatic follow-up is off for this task"),
        ({"party": "none"}, "nobody is assigned to it"),
        ({"completes_on": EventType.customs_hold}, "there is no approved reminder template for it"),
        ({"completes_on": None}, "there is no approved reminder template for it"),
    ],
)
def test_failing_rule_escalates_with_reason(db, fields, why):
    task = seed_task(db, **fields)
    mailer = StubMailer()
    result = run(db, mailer)
    db.refresh(task)
    assert (result.escalated, mailer.sent, task.status) == (1, [], TaskStatus.escalated)
    [alert] = alerts(db, task)
    assert (alert.kind, alert.user_id) == (AlertKind.escalated, "user_a")
    assert alert.text == f"Pickup confirmation for PO-1042 needs you: {why}."


# A contact who has nothing to do with this shipment is never emailed.
def test_contact_not_on_the_shipment_escalates(db):
    stranger = Contact(user_id="user_a", name="Ann Lee", email="ann@elsewhere.example", role=ContactRole.trucker)
    db.add(stranger)
    db.flush()
    task = seed_task(db, party=stranger.id)
    mailer = StubMailer()
    run(db, mailer)
    db.refresh(task)
    assert (task.status, mailer.sent) == (TaskStatus.escalated, [])
    assert alerts(db, task)[0].text.endswith("the contact is not linked to this shipment.")


# Three reminders a day apart go unanswered; the fourth day escalates instead, and alerts once.
def test_three_unanswered_reminders_escalate_once(db):
    task = seed_task(db)
    mailer = StubMailer()
    for day in range(3):
        assert run(db, mailer, now=NOW + day * DAY).sent == 1
    assert run(db, mailer, now=NOW + 3 * DAY).escalated == 1
    assert run(db, mailer, now=NOW + 4 * DAY).escalated == 0  # escalated tasks are not looked at again

    db.refresh(task)
    assert (task.status, task.reminder_count, len(mailer.sent)) == (TaskStatus.escalated, 3, 3)
    kinds = [a.kind for a in alerts(db, task)]
    assert kinds == [AlertKind.reminder_sent] * 3 + [AlertKind.escalated]
    assert alerts(db, task)[-1].text == "Pickup confirmation for PO-1042 needs you: no reply after 3 reminders."


# ---------- Scope ----------


# The manual run touches only the caller's shipments.
def test_owner_scoped_run_ignores_other_accounts(db):
    mine = seed_task(db, user_id="user_a", po_number="PO-A")
    theirs = seed_task(db, user_id="user_b", po_number="PO-B")
    mailer = StubMailer()
    result = run(db, mailer, owner_user_id="user_a")
    db.refresh(theirs)
    assert result.task_ids_sent == [mine.id]
    assert (theirs.status, theirs.reminder_count) == (TaskStatus.waiting, 0)
