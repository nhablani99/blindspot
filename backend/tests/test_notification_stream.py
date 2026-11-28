"""GET /api/notifications/stream: a snapshot of pending updates, then additions and removals as they happen."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Optional

import anyio
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.auth import require_user
from app.comms.routes import latest_post_id, stream_posts
from app.config import settings
from app.main import app
from app.notifications.decisions import accept_update
from app.notifications.routes import StreamTiming, get_session_factory, get_stream_timing, shipment_versions
from app.notifications.stream import notification_events
from app.models import ChannelPost, Department, EventType, MessageSent, TeamMember
from tests.test_notifications import seed_update


class Item(BaseModel):
    id: int
    summary: str


A, B, C = Item(id=1, summary="a"), Item(id=2, summary="b"), Item(id=3, summary="c")


# Collect every event the generator yields when each poll returns the next list in `polls`.
def collect(polls: list[list[Item]]) -> list[dict]:
    answers = iter(polls)

    # The next list of pending items, as the database would return it.
    async def fetch() -> list[Item]:
        return next(answers)

    # No waiting between polls in tests.
    async def no_wait(_: float) -> None:
        return None

    async def run() -> list[dict]:
        return [e async for e in notification_events(fetch, poll_seconds=3, polls=len(polls) - 1, sleep=no_wait)]

    return anyio.run(run)


# ---------- The event sequence (pure) ----------


# The first event is the full pending list, so a reconnecting page can replace what it shows.
def test_first_event_is_a_snapshot():
    [event] = collect([[B, A]])
    assert event["event"] == "snapshot"
    assert [i["id"] for i in json.loads(event["data"])] == [2, 1]


# A new pending update is pushed once, with its id; one that stops being pending is announced as removed.
def test_additions_and_removals_are_pushed_once():
    events = collect([[A], [A, B], [A, B], [B, C]])
    assert [(e["event"], e.get("id")) for e in events[1:]] == [
        ("notification", "2"),
        ("notification", "3"),
        ("removed", "1"),
    ]
    assert json.loads(events[1]["data"]) == {"id": 2, "summary": "b"}
    assert json.loads(events[3]["data"]) == {"id": 1}


# Several new updates in one poll arrive oldest first.
def test_new_updates_arrive_oldest_first():
    events = collect([[], [C, B]])
    assert [e["id"] for e in events[1:]] == ["2", "3"]


# Nothing changes, nothing is sent (the keep-alive ping is sse-starlette's job).
def test_quiet_polls_send_nothing():
    assert len(collect([[A], [A], [A]])) == 1


# ---------- Shipment changes (pure) ----------


# Collect the shipment_updated events when each poll returns the next versions in `versions`.
def collect_versions(versions: list[dict[int, tuple]]) -> list[dict]:
    answers = iter(versions)

    # No pending updates in these tests; only the versions move.
    async def fetch() -> list[Item]:
        return []

    # The next shipment versions, as the database would return them.
    async def fetch_versions() -> dict[int, tuple]:
        return next(answers)

    # No waiting between polls in tests.
    async def no_wait(_: float) -> None:
        return None

    async def run() -> list[dict]:
        events = notification_events(fetch, poll_seconds=3, polls=len(versions) - 1, sleep=no_wait, fetch_versions=fetch_versions)
        return [e async for e in events if e["event"] == "shipment_updated"]

    return anyio.run(run)


# A shipment whose version moves is announced once, by id; the versions seen at connect are not.
def test_changed_shipment_is_announced_once():
    events = collect_versions([{1: ("t0", 0), 2: ("t0", 0)}, {1: ("t0", 1), 2: ("t0", 0)}, {1: ("t0", 1), 2: ("t0", 0)}])
    assert [json.loads(e["data"]) for e in events] == [{"shipment_id": 1}]


# A shipment that appears mid-stream (a PO confirmed in another tab) is announced too.
def test_new_shipment_is_announced():
    events = collect_versions([{1: ("t0", 0)}, {1: ("t0", 0), 7: ("t1", 0)}])
    assert [json.loads(e["data"]) for e in events] == [{"shipment_id": 7}]


# Several shipments changing in one poll each get an event, in id order.
def test_several_changes_in_one_poll_arrive_in_id_order():
    events = collect_versions([{1: ("t0", 0), 2: ("t0", 0)}, {1: ("t1", 0), 2: ("t0", 3)}])
    assert [json.loads(e["data"])["shipment_id"] for e in events] == [1, 2]


# Accepting an update moves its shipment's version, even when no shipment column changes,
# and leaves other users' shipments out.
def test_accepting_an_update_moves_the_shipment_version(db):
    update, shipment = seed_update(db, event_type=EventType.document_received, extracted={})
    seed_update(db, po_number="PO-9", user_id="user_b")
    before = shipment_versions(db, "user_a")
    assert list(before) == [shipment.id]
    accept_update(db, update)
    db.flush()
    assert shipment_versions(db, "user_a")[shipment.id] != before[shipment.id]


# ---------- The endpoint ----------


@pytest.fixture
def streaming(db):
    """The stream on the rolled-back session, ending right after the snapshot."""

    @contextmanager
    def same_session():
        yield db

    app.dependency_overrides[get_session_factory] = lambda: same_session
    app.dependency_overrides[get_stream_timing] = lambda: StreamTiming(poll_seconds=0, lifetime_seconds=0)

    # Sign in as a user and return a client.
    def sign_in(user_id: str) -> TestClient:
        app.dependency_overrides[require_user] = lambda: user_id
        return TestClient(app)

    yield sign_in
    app.dependency_overrides.clear()


# The parsed SSE events of one stream request.
def read_events(client: TestClient) -> list[dict]:
    with client.stream("GET", "/api/notifications/stream") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        raw = "".join(response.iter_text())
    events = []
    for block in raw.replace("\r\n", "\n").split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in fields:
            events.append(fields)
    return events


# The snapshot carries the user's pending updates with what a card needs, and nobody else's.
def test_stream_sends_only_the_users_pending_updates(streaming, db):
    mine, _ = seed_update(db, po_number="PO-1042", confidence=0.4)
    seed_update(db, po_number="PO-9", user_id="user_b")
    [snapshot] = read_events(streaming("user_a"))
    assert snapshot["event"] == "snapshot"
    [card] = json.loads(snapshot["data"])
    assert (card["id"], card["po_number"], card["confidence"], card["check_closely"]) == (mine.id, "PO-1042", 0.4, True)
    assert card["email"]["id"] == mine.email_id


# Without a session token there is no stream.
def test_stream_without_token_returns_401(monkeypatch):
    monkeypatch.setattr(settings, "clerk_secret_key", "sk_test_placeholder")
    assert TestClient(app).get("/api/notifications/stream").status_code == 401


# ---------- Team channel posts (pure) ----------


class PostItem(BaseModel):
    id: int
    body: str
    acknowledged_at: Optional[datetime] = None


ACKED = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


# Collect the channel events when each poll returns the next list of posts in `polls`.
def collect_posts(polls: list[list[PostItem]]) -> list[tuple[str, int, Optional[str]]]:
    answers = iter(polls)

    # No pending updates in these tests; only the posts move.
    async def fetch() -> list[Item]:
        return []

    # The next posts, as the database would return them.
    async def fetch_posts() -> list[PostItem]:
        return next(answers)

    # No waiting between polls in tests.
    async def no_wait(_: float) -> None:
        return None

    async def run() -> list[dict]:
        events = notification_events(fetch, poll_seconds=3, polls=len(polls) - 1, sleep=no_wait, fetch_posts=fetch_posts)
        return [e async for e in events if e["event"].startswith("channel_")]

    return [(e["event"], int(e["id"]), json.loads(e["data"])["acknowledged_at"]) for e in anyio.run(run)]


# A new post is pushed once; its "Got it" is pushed once more with the whole post.
def test_new_post_then_its_acknowledgement():
    new, acked = PostItem(id=5, body="b"), PostItem(id=5, body="b", acknowledged_at=ACKED)
    assert collect_posts([[], [new], [new], [acked], [acked]]) == [
        ("channel_post", 5, None),
        ("channel_post_acked", 5, ACKED.isoformat().replace("+00:00", "Z")),
    ]


# Posts already seen at connect are not announced again.
def test_posts_at_connect_are_not_announced():
    assert collect_posts([[PostItem(id=1, body="a")], [PostItem(id=1, body="a")]]) == []


# A post first seen already acknowledged (an older post acked mid-stream) arrives as an ack.
def test_post_first_seen_acknowledged():
    assert [e[:2] for e in collect_posts([[], [PostItem(id=2, body="a", acknowledged_at=ACKED)]])] == [("channel_post_acked", 2)]


# Several new posts in one poll arrive in id order.
def test_new_posts_arrive_in_id_order():
    assert [e[1] for e in collect_posts([[], [PostItem(id=9, body="b"), PostItem(id=4, body="a")]])] == [4, 9]


# ---------- Team channel posts (database) ----------


# A channel post on the user's PO shipment, flushed.
def seed_post(db, user_id="user_a", po_number="PO-1042", department=Department.store):
    update, shipment = seed_update(db, user_id=user_id, po_number=po_number)
    message = MessageSent(shipment_id=shipment.id, department=department, update_id=update.id, subject="s", body="b", auto_sent=False, status="sent")
    db.add(message)
    db.flush()
    post = ChannelPost(department=department, shipment_id=shipment.id, message_id=message.id, body=f"post {po_number}")
    db.add(post)
    db.flush()
    return post


# Only posts after the stream's start, or acknowledged since it, are read; and only readable ones.
def test_stream_posts_reads_only_new_readable_changes(db):
    older = seed_post(db, po_number="PO-1")
    after_id, since = latest_post_id(db), datetime.now(UTC)
    newer = seed_post(db, po_number="PO-2")
    seed_post(db, user_id="user_b", po_number="PO-9")  # another account's
    assert [p.id for p in stream_posts(db, "user_a", after_id=after_id, since=since)] == [newer.id]

    older.acknowledged_by, older.acknowledged_at = "user_a", datetime.now(UTC)
    db.add(older)
    db.flush()
    assert [p.id for p in stream_posts(db, "user_a", after_id=after_id, since=since)] == [older.id, newer.id]


# A team member streams their department's posts for their owner, and no other department's.
def test_stream_posts_for_a_team_member(db):
    after_id, since = latest_post_id(db), datetime.now(UTC)
    store = seed_post(db, po_number="PO-1", department=Department.store)
    seed_post(db, po_number="PO-2", department=Department.marketing)
    db.add(TeamMember(owner_user_id="user_a", user_id="user_maya", name="Maya", department=Department.store))
    db.flush()
    [post] = stream_posts(db, "user_maya", after_id=after_id, since=since)
    assert (post.id, post.po_number, post.department) == (store.id, "PO-1", Department.store)
    assert stream_posts(db, "user_nobody", after_id=after_id, since=since) == []
