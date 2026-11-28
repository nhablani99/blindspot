"""GET /api/notifications/stream: a snapshot of pending updates, then additions and removals as they happen."""

import json
from contextlib import contextmanager

import anyio
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.auth import require_user
from app.config import settings
from app.main import app
from app.notifications.routes import StreamTiming, get_session_factory, get_stream_timing
from app.notifications.stream import notification_events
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
