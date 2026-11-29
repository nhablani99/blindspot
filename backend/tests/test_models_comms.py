"""Team members, department drafts and channel posts: the internal team channel's tables."""

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import (
    ChannelPost,
    Contact,
    ContactRole,
    Department,
    MessageSent,
    PurchaseOrder,
    Shipment,
    TeamMember,
)


# A shipment on a new PO, flushed.
def make_shipment(db, po_number="PO-COMMS-1"):
    supplier = Contact(user_id="user_owner", name="Li Wei", email=f"{po_number}@yantian.example", role=ContactRole.factory)
    db.add(supplier)
    db.flush()
    po = PurchaseOrder(po_number=po_number, user_id="user_owner", supplier_id=supplier.id)
    db.add(po)
    db.flush()
    shipment = Shipment(po_id=po.id, current_eta=date(2026, 12, 10))
    db.add(shipment)
    db.flush()
    return shipment


# A department draft for the shipment, flushed.
def make_draft(db, shipment, department=Department.marketing):
    draft = MessageSent(
        shipment_id=shipment.id, department=department, subject="PO-COMMS-1 delayed", body="Please pause the promo.", auto_sent=False
    )
    db.add(draft)
    db.flush()
    return draft


# A team member belongs to one owner's team and one department.
def test_team_member_round_trips(db):
    member = TeamMember(owner_user_id="user_owner", user_id="user_maya", name="Maya", department=Department.marketing)
    db.add(member)
    db.flush()
    db.expire_all()
    stored = db.get(TeamMember, member.id)
    assert stored.department is Department.marketing
    assert (stored.owner_user_id, stored.user_id, stored.name) == ("user_owner", "user_maya", "Maya")


# The same person cannot be in the same owner's department twice.
def test_team_member_is_unique_per_owner_and_department(db):
    db.add(TeamMember(owner_user_id="user_owner", user_id="user_maya", name="Maya", department=Department.marketing))
    db.flush()
    db.add(TeamMember(owner_user_id="user_owner", user_id="user_maya", name="Maya", department=Department.marketing))
    with pytest.raises(IntegrityError):
        db.flush()


# A draft addressed to a department needs no contact.
def test_department_draft_needs_no_recipient(db):
    draft = make_draft(db, make_shipment(db))
    db.expire_all()
    stored = db.get(MessageSent, draft.id)
    assert stored.recipient_id is None
    assert stored.department is Department.marketing
    assert stored.status == "draft"


# A message must go to a contact or a department, never both and never neither.
@pytest.mark.parametrize("with_contact, with_department", [(False, False), (True, True)])
def test_message_has_exactly_one_destination(db, with_contact, with_department):
    shipment = make_shipment(db)
    contact = Contact(user_id="user_owner", name="Ops", email="ops@trucker.example", role=ContactRole.trucker)
    db.add(contact)
    db.flush()
    db.add(
        MessageSent(
            shipment_id=shipment.id,
            recipient_id=contact.id if with_contact else None,
            department=Department.store if with_department else None,
            subject="s",
            body="b",
            auto_sent=False,
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


# A post round-trips and starts unacknowledged.
def test_channel_post_round_trips(db):
    shipment = make_shipment(db)
    draft = make_draft(db, shipment)
    post = ChannelPost(department=Department.marketing, shipment_id=shipment.id, message_id=draft.id, body="Pause the promo.")
    db.add(post)
    db.flush()
    db.expire_all()
    stored = db.get(ChannelPost, post.id)
    assert stored.department is Department.marketing
    assert stored.posted_at.tzinfo is not None
    assert (stored.acknowledged_by, stored.acknowledged_at) == (None, None)


# One draft becomes at most one post, so approving twice cannot post twice.
def test_one_post_per_message(db):
    shipment = make_shipment(db)
    draft = make_draft(db, shipment)
    db.add(ChannelPost(department=Department.marketing, shipment_id=shipment.id, message_id=draft.id, body="a"))
    db.flush()
    db.add(ChannelPost(department=Department.marketing, shipment_id=shipment.id, message_id=draft.id, body="b"))
    with pytest.raises(IntegrityError):
        db.flush()


# Department values outside the fixed list are rejected by the database.
def test_department_is_checked(db):
    from sqlalchemy import text

    with pytest.raises(IntegrityError):
        db.execute(
            text("INSERT INTO team_members (owner_user_id, user_id, name, department) VALUES ('o', 'u', 'n', 'finance')")
        )
