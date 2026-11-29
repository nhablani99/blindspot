"""Slice 3: emails from inbox and spam, and their PDF attachments."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import Attachment, Contact, ContactRole, Email, PurchaseOrder, Shipment


# Insert a shipment (with PO and supplier) and return it.
def make_shipment(db):
    supplier = Contact(user_id="user_test", name="Li Wei", email="sales@yantian-cookware.cn", role=ContactRole.factory)
    db.add(supplier)
    db.flush()
    po = PurchaseOrder(po_number="PO-1042", user_id="user_test", supplier_id=supplier.id)
    db.add(po)
    db.flush()
    shipment = Shipment(po_id=po.id, container_no="MSKU7731026")
    db.add(shipment)
    db.flush()
    return shipment


# Insert an email, optionally linked to a shipment.
def make_email(db, message_id="<ab12@forwarder.example>", shipment_id=None):
    email = Email(
        message_id=message_id,
        from_address="ops@forwarder.example",
        subject="MSKU7731026 rolled to MSC Aurora",
        body="Container rolled. New ETA Long Beach Nov 24.",
        received_at=datetime(2026, 11, 2, 9, 30, tzinfo=UTC),
        shipment_id=shipment_id,
    )
    db.add(email)
    db.flush()
    return email


# The same message id cannot be saved twice.
def test_the_same_message_id_cannot_be_saved_twice(db):
    make_email(db, message_id="<dup@forwarder.example>")
    with pytest.raises(IntegrityError):
        make_email(db, message_id="<dup@forwarder.example>")


# New email defaults to inbox and unprocessed.
def test_new_email_defaults_to_inbox_and_unprocessed(db):
    email = make_email(db)
    db.expire_all()
    stored = db.get(Email, email.id)
    assert (stored.folder, stored.processed) == ("inbox", False)


# Received at keeps its timezone.
def test_received_at_keeps_its_timezone(db):
    email = make_email(db)
    db.expire_all()
    assert db.get(Email, email.id).received_at == datetime(2026, 11, 2, 9, 30, tzinfo=UTC)


# Deleting a shipment keeps its emails but unlinks them.
def test_deleting_a_shipment_keeps_its_emails_but_unlinks_them(db):
    shipment = make_shipment(db)
    email = make_email(db, shipment_id=shipment.id)
    db.execute(text("DELETE FROM shipments WHERE id = :id"), {"id": shipment.id})
    db.expire_all()
    stored = db.get(Email, email.id)
    assert stored is not None
    assert stored.shipment_id is None


# Deleting an email deletes its attachments.
def test_deleting_an_email_deletes_its_attachments(db):
    email = make_email(db)
    db.add(Attachment(email_id=email.id, filename="arrival_notice.pdf", extraction_method="pdfplumber"))
    db.flush()
    db.execute(text("DELETE FROM emails WHERE id = :id"), {"id": email.id})
    remaining = db.execute(text("SELECT count(*) FROM attachments WHERE email_id = :id"), {"id": email.id}).scalar()
    assert remaining == 0


# Foreign key columns are indexed.
@pytest.mark.parametrize(("table", "column"), [("emails", "shipment_id"), ("attachments", "email_id")])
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


# ---------- Intake agent additions ----------


# An attachment keeps the PDF itself, byte for byte, so the intake agent can read it.
def test_attachment_stores_pdf_bytes(db):
    email = make_email(db)
    pdf = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\nbinary-safe\x00\xff"
    attachment = Attachment(email_id=email.id, filename="invoice.pdf", content=pdf)
    db.add(attachment)
    db.flush()
    db.expire_all()
    assert db.get(Attachment, attachment.id).content == pdf


# An email belongs to the inbox owner; older rows may have none.
def test_email_has_optional_owner(db):
    owned = make_email(db, message_id="<owned@forwarder.example>")
    owned.user_id = "user_test"
    db.add(owned)
    unowned = make_email(db, message_id="<unowned@forwarder.example>")
    db.flush()
    db.expire_all()
    assert (db.get(Email, owned.id).user_id, db.get(Email, unowned.id).user_id) == ("user_test", None)


# Emails are looked up by owner, so that column is indexed.
def test_email_user_id_is_indexed(db):
    indexed = db.execute(
        text(
            """
            SELECT 1 FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]
            WHERE i.indrelid = CAST('emails' AS regclass) AND a.attname = 'user_id'
            """
        )
    ).scalar()
    assert indexed == 1
