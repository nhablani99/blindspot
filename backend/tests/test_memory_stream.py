"""The memory agent on the live stream: memory_alert and channel_post_reminder events."""

import json

import anyio
from pydantic import BaseModel

from app.agents.memory import alerts_after, latest_alert_id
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


# The stream's alert source: a user's own alerts after the id seen at connect, with a link to the shipment.
def test_alert_source_is_private_and_starts_at_connect(db):
    _, shipment = seed_update(db)
    _, other = seed_update(db, user_id="user_b", po_number="PO-9")
    db.add(Alert(user_id="user_a", kind=AlertKind.escalated, shipment_id=shipment.id, text="old"))
    db.flush()
    after = latest_alert_id(db)
    db.add_all(
        [
            Alert(user_id="user_a", kind=AlertKind.reminder_sent, shipment_id=shipment.id, text="Sent a reminder"),
            Alert(user_id="user_b", kind=AlertKind.reminder_sent, shipment_id=other.id, text="not yours"),
        ]
    )
    db.flush()
    [alert] = alerts_after(db, "user_a", after_id=after)
    out = alert_out(alert)
    assert (out.text, out.kind, out.link) == ("Sent a reminder", AlertKind.reminder_sent, f"/dashboard/shipments/{shipment.id}")
