"""Slice 5: task memory and the log of every message the agents sent."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import Contact, ContactRole, MessageSent, PurchaseOrder, Shipment, Task, TaskStatus


# Insert a shipment plus a trucker contact; return both.
def make_shipment_and_trucker(db):
    supplier = Contact(user_id="user_test", name="Li Wei", email="sales@yantian-cookware.cn", role=ContactRole.factory)
    trucker = Contact(user_id="user_test", name="Dana Ruiz", email="dispatch@harbor-trucking.example", role=ContactRole.trucker)
    db.add_all([supplier, trucker])
    db.flush()
    po = PurchaseOrder(po_number="PO-1042", user_id="user_test", supplier_id=supplier.id)
    db.add(po)
    db.flush()
    shipment = Shipment(po_id=po.id)
    db.add(shipment)
    db.flush()
    return shipment, trucker


# Insert a pickup-confirmation task waiting on the trucker.
def make_task(db, shipment, trucker):
    task = Task(
        shipment_id=shipment.id,
        party_id=trucker.id,
        description="Pickup confirmation",
        due_at=datetime(2026, 11, 25, 17, 0, tzinfo=UTC),
    )
    db.add(task)
    db.flush()
    return task


# Insert an automatic reminder about the task.
def make_reminder(db, shipment, trucker, task=None):
    message = MessageSent(
        shipment_id=shipment.id,
        recipient_id=trucker.id,
        task_id=task.id if task else None,
        subject="Pickup Nov 25: please confirm",
        body="Can you confirm the Nov 25 pickup for MSKU7731026?",
        auto_sent=True,
    )
    db.add(message)
    db.flush()
    return message


# New task waits with auto followup on and no reminders.
def test_new_task_waits_with_auto_followup_on_and_no_reminders(db):
    task = make_task(db, *make_shipment_and_trucker(db))
    db.expire_all()
    stored = db.get(Task, task.id)
    assert (stored.status, stored.auto_followup, stored.reminder_count, stored.last_contacted_at) == (
        TaskStatus.waiting,
        True,
        0,
        None,
    )


# A task can wait on nobody yet (e.g. booking confirmation before the forwarder is known).
def test_task_can_be_created_without_a_party(db):
    shipment, _ = make_shipment_and_trucker(db)
    task = Task(
        shipment_id=shipment.id,
        party_id=None,
        description="Booking confirmation",
        due_at=datetime(2026, 11, 1, 17, 0, tzinfo=UTC),
        auto_followup=False,
    )
    db.add(task)
    db.flush()
    db.expire_all()
    assert db.get(Task, task.id).party_id is None


# Task due at keeps its timezone.
def test_task_due_at_keeps_its_timezone(db):
    task = make_task(db, *make_shipment_and_trucker(db))
    db.expire_all()
    assert db.get(Task, task.id).due_at == datetime(2026, 11, 25, 17, 0, tzinfo=UTC)


# Task status accepts escalated and rejects unknown values.
def test_task_status_accepts_escalated_and_rejects_unknown_values(db):
    task = make_task(db, *make_shipment_and_trucker(db))
    db.execute(text("UPDATE tasks SET status = 'escalated' WHERE id = :id"), {"id": task.id})
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE tasks SET status = 'forgotten' WHERE id = :id"), {"id": task.id})


# New message starts as a draft.
def test_new_message_starts_as_a_draft(db):
    shipment, trucker = make_shipment_and_trucker(db)
    message = make_reminder(db, shipment, trucker)
    db.expire_all()
    stored = db.get(MessageSent, message.id)
    assert (stored.status, stored.sent_at) == ("draft", None)


# Deleting a shipment deletes its tasks and messages.
def test_deleting_a_shipment_deletes_its_tasks_and_messages(db):
    shipment, trucker = make_shipment_and_trucker(db)
    task = make_task(db, shipment, trucker)
    make_reminder(db, shipment, trucker, task)
    shipment_id = shipment.id
    db.execute(text("DELETE FROM shipments WHERE id = :id"), {"id": shipment_id})
    counts = db.execute(
        text(
            "SELECT (SELECT count(*) FROM tasks WHERE shipment_id = :id), "
            "(SELECT count(*) FROM messages_sent WHERE shipment_id = :id)"
        ),
        {"id": shipment_id},
    ).one()
    assert tuple(counts) == (0, 0)


# Deleting a task keeps its reminders in the log.
def test_deleting_a_task_keeps_its_reminders_in_the_log(db):
    shipment, trucker = make_shipment_and_trucker(db)
    task = make_task(db, shipment, trucker)
    message = make_reminder(db, shipment, trucker, task)
    db.execute(text("DELETE FROM tasks WHERE id = :id"), {"id": task.id})
    db.expire_all()
    assert db.get(MessageSent, message.id).task_id is None


# A contact we are waiting on cannot be deleted.
def test_a_contact_we_are_waiting_on_cannot_be_deleted(db):
    shipment, trucker = make_shipment_and_trucker(db)
    make_task(db, shipment, trucker)
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM contacts WHERE id = :id"), {"id": trucker.id})


# A contact we have messaged cannot be deleted.
def test_a_contact_we_have_messaged_cannot_be_deleted(db):
    shipment, trucker = make_shipment_and_trucker(db)
    make_reminder(db, shipment, trucker)
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM contacts WHERE id = :id"), {"id": trucker.id})


# Foreign key columns are indexed.
@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("tasks", "shipment_id"),
        ("tasks", "party_id"),
        ("messages_sent", "shipment_id"),
        ("messages_sent", "recipient_id"),
        ("messages_sent", "task_id"),
        ("messages_sent", "update_id"),
    ],
)
def test_foreign_key_columns_are_indexed(db, table, column):
    indexed = db.execute(
        text(
            """
            SELECT 1 FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]
            WHERE i.indrelid = CAST(:t AS regclass) AND a.attname = :c
            """
        ),
        {"t": table, "c": column},
    ).scalar()
    assert indexed == 1
