"""Slice 1: contacts, products, purchase orders and their items."""

from datetime import UTC, date
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import Contact, ContactRole, POItem, Product, PurchaseOrder


# Insert a supplier contact and return it with its id.
def make_supplier(db, email="sales@yantian-cookware.cn"):
    supplier = Contact(user_id="user_test", name="Li Wei", email=email, company="Yantian Cookware", role=ContactRole.factory)
    db.add(supplier)
    db.flush()
    return supplier


# Insert a product and return it with its id.
def make_product(db, sku="DO-5QT-RED", user_id="user_test"):
    product = Product(user_id=user_id, sku=sku, name="Dutch oven 5qt", stock_on_hand=420, daily_sales_rate=35.0)
    db.add(product)
    db.flush()
    return product


# Insert a purchase order for the given supplier.
def make_po(db, supplier, po_number="PO-1042"):
    po = PurchaseOrder(po_number=po_number, user_id="user_test", supplier_id=supplier.id, expected_ready_date=date(2026, 11, 1))
    db.add(po)
    db.flush()
    return po


# Contact role is stored as text not a postgres enum.
def test_contact_role_is_stored_as_text_not_a_postgres_enum(db):
    data_type = db.execute(
        text("SELECT data_type FROM information_schema.columns WHERE table_name='contacts' AND column_name='role'")
    ).scalar()
    assert data_type == "character varying"


# Contact role rejects values outside the enum.
def test_contact_role_rejects_values_outside_the_enum(db):
    with pytest.raises(IntegrityError):
        db.execute(text("INSERT INTO contacts (name, email, role) VALUES ('X', 'x@example.com', 'pirate')"))


# Contact round trips role as enum.
def test_contact_round_trips_role_as_enum(db):
    supplier = make_supplier(db)
    db.expire_all()
    assert db.get(Contact, supplier.id).role is ContactRole.factory


# Two users can each have a product with the same SKU.
def test_product_sku_is_unique_per_user(db):
    make_product(db, sku="DO-5QT-RED")
    assert make_product(db, sku="DO-5QT-RED", user_id="user_other").id is not None


# Product sku is unique for one user.
def test_product_sku_is_unique(db):
    make_product(db, sku="DO-5QT-RED")
    with pytest.raises(IntegrityError):
        make_product(db, sku="DO-5QT-RED")


# Po number is unique for one user.
def test_po_number_is_unique(db):
    supplier = make_supplier(db)
    make_po(db, supplier, "PO-1042")
    with pytest.raises(IntegrityError):
        make_po(db, supplier, "PO-1042")


# Two users can each have a PO with the same number: numbers come from each customer's own system.
def test_po_number_is_unique_per_user(db):
    supplier = make_supplier(db)
    make_po(db, supplier, "PO-1042")
    other = PurchaseOrder(po_number="PO-1042", user_id="user_other", supplier_id=supplier.id)
    db.add(other)
    db.flush()
    assert other.id is not None


# Po created at is timezone aware utc.
def test_po_created_at_is_timezone_aware_utc(db):
    po = make_po(db, make_supplier(db))
    db.expire_all()
    created = db.get(PurchaseOrder, po.id).created_at
    assert created.tzinfo is not None
    assert created.utcoffset() == UTC.utcoffset(None)


# Unit price keeps exact cents.
def test_unit_price_keeps_exact_cents(db):
    po = make_po(db, make_supplier(db))
    item = POItem(po_id=po.id, product_id=make_product(db).id, quantity=2000, unit_price=Decimal("18.10"))
    db.add(item)
    db.flush()
    db.expire_all()
    stored = db.get(POItem, item.id).unit_price
    assert stored == Decimal("18.10")
    assert isinstance(stored, Decimal)


# Deleting a po deletes its items.
def test_deleting_a_po_deletes_its_items(db):
    po = make_po(db, make_supplier(db))
    db.add(POItem(po_id=po.id, product_id=make_product(db).id, quantity=2000))
    db.flush()
    db.execute(text("DELETE FROM purchase_orders WHERE id = :id"), {"id": po.id})
    remaining = db.execute(text("SELECT count(*) FROM po_items WHERE po_id = :id"), {"id": po.id}).scalar()
    assert remaining == 0


# A product on a po cannot be deleted.
def test_a_product_on_a_po_cannot_be_deleted(db):
    product = make_product(db)
    db.add(POItem(po_id=make_po(db, make_supplier(db)).id, product_id=product.id, quantity=10))
    db.flush()
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM products WHERE id = :id"), {"id": product.id})


# A supplier with pos cannot be deleted.
def test_a_supplier_with_pos_cannot_be_deleted(db):
    supplier = make_supplier(db)
    make_po(db, supplier)
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM contacts WHERE id = :id"), {"id": supplier.id})


# Foreign key columns are indexed.
@pytest.mark.parametrize(
    ("table", "column"),
    [("purchase_orders", "supplier_id"), ("po_items", "po_id"), ("po_items", "product_id")],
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
