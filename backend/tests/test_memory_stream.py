"""The memory agent on the live stream: memory_alert and channel_post_reminder events."""

import json

import anyio
from pydantic import BaseModel

from app.agents.memory import alerts_after, recent_alerts_floor
from app.agents.routes import alert_out
from app.models import Alert, AlertKind
from app.notifications.stream import notification_events
from tests.test_notifications import seed_update


class Item(BaseModel):
    id: int
    text: str


# Every event the stream yields when the alert and reminder sources answer each poll from the lists given.
def collect(alert_polls: list[list[Item]], reminder_polls: list[list[Item]]) -> list[dict]:
    alerts, reminders = iter(alert_polls), iter(reminder_polls)

    # No pending updates in these tests.
    async def fetch() -> list:
        return []

    # The next poll's alerts.
    async def fetch_alerts() -> list[Item]:
        return next(alerts)

    # The next poll's reminded posts.
    async def fetch_reminders() -> list[Item]:
        return next(reminders)

    # No waiting between polls in tests.
    async def no_wait(_: float) -> None:
        return None

    async def run() -> list[dict]:
        events = notification_events(
            fetch, poll_seconds=3, polls=len(alert_polls), sleep=no_wait, fetch_alerts=fetch_alerts, fetch_reminders=fetch_reminders
        )
        return [e async for e in events if e["event"] != "snapshot"]

    return anyio.run(run)


A1, A2 = Item(id=1, text="Sent a reminder"), Item(id=2, text="Needs you")
P9 = Item(id=9, text="post")


# Each new alert and each reminded post is pushed once, in id order, however many polls still return it.
def test_alerts_and_reminders_are_pushed_once():
    events = collect([[A1], [A2, A1], [A1, A2]], [[], [P9], [P9]])
    assert [(e["event"], e["id"]) for e in events] == [
        ("memory_alert", "1"),
        ("memory_alert", "2"),
        ("channel_post_reminder", "9"),
    ]
    assert json.loads(events[0]["data"]) == {"id": 1, "text": "Sent a reminder"}


# The stream's alert source: a user's own recent alerts, including ones written while no page was open,
# with a link to the shipment.
def test_alert_source_replays_recent_alerts_and_is_private(db):
    _, shipment = seed_update(db)
    _, other = seed_update(db, user_id="user_b", po_number="PO-9")
    db.add(Alert(user_id="user_a", kind=AlertKind.escalated, shipment_id=shipment.id, text="Needs you"))
    db.flush()
    after = recent_alerts_floor(db, "user_a")
    db.add_all(
        [
            Alert(user_id="user_a", kind=AlertKind.reminder_sent, shipment_id=shipment.id, text="Sent a reminder"),
            Alert(user_id="user_b", kind=AlertKind.reminder_sent, shipment_id=other.id, text="not yours"),
        ]
    )
    db.flush()
    alerts = alerts_after(db, "user_a", after_id=after)
    assert [a.text for a in alerts] == ["Needs you", "Sent a reminder"]
    out = alert_out(alerts[1])
    assert (out.text, out.kind, out.link) == ("Sent a reminder", AlertKind.reminder_sent, f"/dashboard/shipments/{shipment.id}")


# A reconnecting page gets at most the user's newest 20 alerts, oldest first; other users' alerts do not count.
def test_alert_replay_is_capped_at_the_newest_20(db):
    _, shipment = seed_update(db)
    _, other = seed_update(db, user_id="user_b", po_number="PO-9")
    for i in range(25):
        db.add(Alert(user_id="user_a", kind=AlertKind.reminder_sent, shipment_id=shipment.id, text=f"a{i}"))
        db.add(Alert(user_id="user_b", kind=AlertKind.reminder_sent, shipment_id=other.id, text=f"b{i}"))
    db.flush()
    alerts = alerts_after(db, "user_a", after_id=recent_alerts_floor(db, "user_a"))
    assert [a.text for a in alerts] == [f"a{i}" for i in range(5, 25)]


# A user with no alerts replays from the start.
def test_alert_replay_floor_without_alerts_is_zero(db):
    assert recent_alerts_floor(db, "nobody") == 0
