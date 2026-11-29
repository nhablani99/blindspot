"""Slice 2: shipments, the hub every inbox record hangs off."""

from datetime import date, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import Contact, ContactRole, PurchaseOrder, Shipment, ShipmentStatus


# Insert a PO (with its supplier) and return it.
def make_po(db, po_number="PO-1042"):
    supplier = Contact(user_id="user_test", name="Li Wei", email="sales@yantian-cookware.cn", role=ContactRole.factory)
    db.add(supplier)
    db.flush()
    po = PurchaseOrder(po_number=po_number, user_id="user_test", supplier_id=supplier.id)
    db.add(po)
    db.flush()
    return po


# Insert a shipment for a new PO and return it.
def make_shipment(db, **fields):
    shipment = Shipment(po_id=make_po(db).id, **fields)
    db.add(shipment)
    db.flush()
    return shipment


# New shipment defaults to booked.
def test_new_shipment_defaults_to_booked(db):
    shipment = make_shipment(db)
    db.expire_all()
    assert db.get(Shipment, shipment.id).status is ShipmentStatus.booked


# Shipment status rejects unknown values.
def test_shipment_status_rejects_unknown_values(db):
    shipment = make_shipment(db)
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE shipments SET status = 'lost_at_sea' WHERE id = :id"), {"id": shipment.id})


# Updated at is timezone aware.
def test_updated_at_is_timezone_aware(db):
    shipment = make_shipment(db)
    db.expire_all()
    assert db.get(Shipment, shipment.id).updated_at.tzinfo is not None


# Updated at moves forward when the shipment changes.
def test_updated_at_moves_forward_when_the_shipment_changes(db):
    shipment = make_shipment(db, current_eta=date(2026, 11, 15))
    first = shipment.updated_at
    shipment.updated_at = first - timedelta(hours=1)  # pretend it was saved an hour ago
    db.flush()
    stale = shipment.updated_at

    shipment.current_eta = date(2026, 11, 24)
    db.flush()
    db.expire_all()

    assert db.get(Shipment, shipment.id).updated_at > stale


# A po with shipments cannot be deleted.
def test_a_po_with_shipments_cannot_be_deleted(db):
    shipment = make_shipment(db)
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM purchase_orders WHERE id = :id"), {"id": shipment.po_id})


# Lookup columns are indexed.
@pytest.mark.parametrize("column", ["po_id", "container_no", "booking_no", "bl_no"])
def test_lookup_columns_are_indexed(db, column):
    indexed = db.execute(
        text(
            """
            SELECT 1 FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]
            WHERE i.indrelid = 'shipments'::regclass AND a.attname = :c
            """
        ),
        {"c": column},
    ).scalar()
    assert indexed == 1


# Find shipment by container number.
def test_find_shipment_by_container_number(db):
    shipment = make_shipment(db, container_no="MSKU7731026", vessel="MSC Aurora")
    found = db.execute(
        text("SELECT id FROM shipments WHERE container_no = :c"), {"c": "MSKU7731026"}
    ).scalar()
    assert found == shipment.id
