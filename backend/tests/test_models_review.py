"""Slice 4: proposed updates (notification box) and accepted timeline events."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import (
    Contact,
    ContactRole,
    Email,
    EventType,
    PurchaseOrder,
    ReviewStatus,
    Shipment,
    TimelineEvent,
    Update,
)


# Insert a shipment and a linked email; return both.
def make_shipment_and_email(db):
    supplier = Contact(user_id="user_test", name="Li Wei", email="sales@yantian-cookware.cn", role=ContactRole.factory)
    db.add(supplier)
    db.flush()
    po = PurchaseOrder(po_number="PO-1042", user_id="user_test", supplier_id=supplier.id)
    db.add(po)
    db.flush()
    shipment = Shipment(po_id=po.id, container_no="MSKU7731026")
    db.add(shipment)
    db.flush()
    email = Email(
        message_id="<roll@forwarder.example>",
        from_address="ops@forwarder.example",
        subject="Rolled to MSC Aurora",
        body="New ETA Nov 24",
        received_at=datetime(2026, 11, 2, 9, 30, tzinfo=UTC),
        shipment_id=shipment.id,
    )
    db.add(email)
    db.flush()
    return shipment, email


# Insert a proposed ETA-change update for that email.
def make_update(db, shipment, email, extracted=None):
    update = Update(
        email_id=email.id,
        shipment_id=shipment.id,
        event_type=EventType.eta_change,
        summary="ETA moved Nov 15 → Nov 24",
        extracted=extracted if extracted is not None else {"old_eta": "2026-11-15", "new_eta": "2026-11-24"},
        confidence=0.93,
    )
    db.add(update)
    db.flush()
    return update


# Extracted round trips nested json.
def test_extracted_round_trips_nested_json(db):
    shipment, email = make_shipment_and_email(db)
    payload = {"new_eta": "2026-11-24", "vessel": {"old": "MSC Mira", "new": "MSC Aurora"}, "ids": ["MSKU7731026"]}
    update = make_update(db, shipment, email, extracted=payload)
    db.expire_all()
    assert db.get(Update, update.id).extracted == payload


# Extracted is stored as jsonb and queryable by key.
def test_extracted_is_stored_as_jsonb_and_queryable_by_key(db):
    shipment, email = make_shipment_and_email(db)
    update = make_update(db, shipment, email)
    found = db.execute(text("SELECT id FROM updates WHERE extracted->>'new_eta' = '2026-11-24'")).scalar()
    data_type = db.execute(
        text("SELECT data_type FROM information_schema.columns WHERE table_name='updates' AND column_name='extracted'")
    ).scalar()
    assert (found, data_type) == (update.id, "jsonb")


# New update waits for review.
def test_new_update_waits_for_review(db):
    shipment, email = make_shipment_and_email(db)
    update = make_update(db, shipment, email)
    db.expire_all()
    stored = db.get(Update, update.id)
    assert (stored.status, stored.reviewed_at) == (ReviewStatus.pending, None)


# Update event type rejects unknown values.
def test_update_event_type_rejects_unknown_values(db):
    shipment, email = make_shipment_and_email(db)
    update = make_update(db, shipment, email)
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE updates SET event_type = 'alien_abduction' WHERE id = :id"), {"id": update.id})


# An update can become at most one timeline event.
def test_an_update_can_become_at_most_one_timeline_event(db):
    shipment, email = make_shipment_and_email(db)
    update = make_update(db, shipment, email)
    occurred = datetime(2026, 11, 2, 9, 30, tzinfo=UTC)
    db.add(TimelineEvent(shipment_id=shipment.id, update_id=update.id, event_type=EventType.eta_change, description="ETA Nov 24", occurred_at=occurred))
    db.flush()
    with pytest.raises(IntegrityError):
        db.add(TimelineEvent(shipment_id=shipment.id, update_id=update.id, event_type=EventType.eta_change, description="ETA Nov 24 again", occurred_at=occurred))
        db.flush()


# An email with updates cannot be deleted.
def test_an_email_with_updates_cannot_be_deleted(db):
    shipment, email = make_shipment_and_email(db)
    make_update(db, shipment, email)
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM emails WHERE id = :id"), {"id": email.id})


# Deleting a shipment removes its timeline and unlinks its updates.
def test_deleting_a_shipment_removes_its_timeline_and_unlinks_its_updates(db):
    shipment, email = make_shipment_and_email(db)
    update = make_update(db, shipment, email)
    db.add(TimelineEvent(shipment_id=shipment.id, update_id=update.id, event_type=EventType.eta_change, description="ETA Nov 24", occurred_at=datetime(2026, 11, 2, tzinfo=UTC)))
    db.flush()

    shipment_id = shipment.id  # read before the row is gone
    db.execute(text("DELETE FROM shipments WHERE id = :id"), {"id": shipment_id})
    db.expire_all()

    events = db.execute(text("SELECT count(*) FROM timeline_events WHERE shipment_id = :id"), {"id": shipment_id}).scalar()
    assert events == 0
    assert db.get(Update, update.id).shipment_id is None


# Deleting an update keeps the fact but drops the source link.
def test_deleting_an_update_keeps_the_fact_but_drops_the_source_link(db):
    shipment, email = make_shipment_and_email(db)
    update = make_update(db, shipment, email)
    event = TimelineEvent(shipment_id=shipment.id, update_id=update.id, event_type=EventType.eta_change, description="ETA Nov 24", occurred_at=datetime(2026, 11, 2, tzinfo=UTC))
    db.add(event)
    db.flush()

    db.execute(text("DELETE FROM updates WHERE id = :id"), {"id": update.id})
    db.expire_all()

    assert db.get(TimelineEvent, event.id).update_id is None


# Foreign key columns are indexed.
@pytest.mark.parametrize(
    ("table", "column"),
    [("updates", "email_id"), ("updates", "shipment_id"), ("timeline_events", "shipment_id"), ("timeline_events", "update_id")],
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
