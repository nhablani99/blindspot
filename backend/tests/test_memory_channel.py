"""Reminding team channels about posts nobody acknowledged within 4 hours (in-app only, once per post)."""

from datetime import UTC, datetime, timedelta

from app.agents.memory import check_overdue_tasks
from app.agents.templates import PlainOpeningPolisher
from app.comms.routes import stream_reminded_posts
from app.models import ChannelPost, Department, MessageSent, TeamMember
from tests.test_memory_service import StubMailer
from tests.test_notifications import seed_update

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


# A marketing post on a user's shipment, posted `age` ago.
def seed_post(db, age: timedelta, *, user_id="user_a", po_number="PO-1042", acknowledged=False) -> ChannelPost:
    update, shipment = seed_update(db, user_id=user_id, po_number=po_number)
    message = MessageSent(shipment_id=shipment.id, department=Department.marketing, update_id=update.id, subject="s", body="b", auto_sent=False, status="sent")
    db.add(message)
    db.flush()
    post = ChannelPost(
        department=Department.marketing,
        shipment_id=shipment.id,
        message_id=message.id,
        body="Pause the Black Friday ad",
        posted_at=NOW - age,
        acknowledged_by="user_m" if acknowledged else None,
        acknowledged_at=NOW - timedelta(hours=1) if acknowledged else None,
    )
    db.add(post)
    db.commit()
    return post


# One run of the memory agent at `now`; sends no email (there are no tasks).
def run(db, now=NOW, **kwargs):
    mailer = StubMailer()
    result = check_overdue_tasks(db, mailer=mailer, polisher=PlainOpeningPolisher(), now=now, **kwargs)
    assert mailer.sent == []  # channel reminders are in-app only
    return result


# An unacknowledged post older than 4 hours is reminded; a newer one and an acknowledged one are not.
def test_reminds_only_quiet_posts_past_4_hours(db):
    quiet = seed_post(db, timedelta(hours=4), po_number="PO-1")
    fresh = seed_post(db, timedelta(hours=3, minutes=59), po_number="PO-2")
    acked = seed_post(db, timedelta(hours=6), po_number="PO-3", acknowledged=True)
    assert run(db).channel_reminders == 1
    for p in (quiet, fresh, acked):
        db.refresh(p)
    assert (quiet.reminded_at, fresh.reminded_at, acked.reminded_at) == (NOW, None, None)


# A post is reminded once, however long it stays unacknowledged.
def test_each_post_is_reminded_once(db):
    post = seed_post(db, timedelta(hours=5))
    assert run(db).channel_reminders == 1
    assert run(db, now=NOW + timedelta(hours=8)).channel_reminders == 0
    db.refresh(post)
    assert post.reminded_at == NOW


# The manual run reminds only the caller's channels.
def test_owner_scoped_run_reminds_only_their_posts(db):
    seed_post(db, timedelta(hours=5), user_id="user_b", po_number="PO-B")
    assert run(db, owner_user_id="user_a").channel_reminders == 0


# The reminder reaches the department's team members too, and stops once someone says "Got it".
def test_reminded_post_reaches_team_members_until_acknowledged(db):
    post = seed_post(db, timedelta(hours=5))
    db.add(TeamMember(owner_user_id="user_a", user_id="user_m", name="Maya", department=Department.marketing))
    db.commit()
    run(db)
    assert [p.id for p in stream_reminded_posts(db, "user_m", since=NOW)] == [post.id]
    assert [p.reminded_at for p in stream_reminded_posts(db, "user_a", since=NOW)] == [NOW]
    assert stream_reminded_posts(db, "user_x", since=NOW) == []
    post.acknowledged_by, post.acknowledged_at = "user_m", NOW + timedelta(minutes=1)
    db.add(post)
    db.commit()
    assert stream_reminded_posts(db, "user_m", since=NOW) == []
