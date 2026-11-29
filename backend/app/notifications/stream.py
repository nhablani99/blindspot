"""The live notification feed as a sequence of server-sent events, independent of HTTP and the database.

    snapshot      every pending update, sent first, so a (re)connecting page replaces what it shows
    notification  one update that became pending since the last poll; id is the update id
    removed       {"id": n} for an update that stopped being pending (reviewed here or in another tab)
    shipment_updated  {"shipment_id": n} for a shipment that changed since the last poll (an accepted
                  update adds a timeline event and may change its fields), or one that is new
    channel_post  a team channel post the user can read, first seen unacknowledged; id is the post id
    channel_post_acked  the same post once someone said "Got it" (or a post first seen already
                  acknowledged). Both carry the whole post, so a page simply upserts it by id.
    memory_alert  something the memory agent did or needs (a reminder sent, a task escalated); id is
                  the alert id. Each alert is sent once per stream; a new stream first replays the
                  user's 20 most recent, so the page drops ones it already has by id.
    channel_post_reminder  a post nobody acknowledged within 4 hours, reminded by the memory agent;
                  carries the whole post. Sent once per post per stream.

New updates are found by polling rather than in-process pub/sub or LISTEN/NOTIFY: it works across
several API workers and whichever process ran intake, at the cost of one indexed query per open
page per poll. LISTEN/NOTIFY can replace fetch() later without changing these events.
"""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Optional, Protocol

import anyio


class Pending(Protocol):
    id: int

    # The item as JSON-ready data.
    def model_dump(self, *, mode: str) -> dict: ...


class Post(Pending, Protocol):
    acknowledged_at: Optional[datetime]


# Each shipment's version (anything that changes when an accepted update lands on it), by shipment id.
Versions = dict[int, tuple]

_UNSEEN = object()


# The channel events for posts that are new or newly acknowledged since `known`, which is updated in place.
def _post_events(posts: list[Post], known: dict[int, Optional[datetime]]) -> list[dict]:
    events = []
    for post in sorted(posts, key=lambda p: p.id):
        before = known.get(post.id, _UNSEEN)
        if before is _UNSEEN:
            name = "channel_post" if post.acknowledged_at is None else "channel_post_acked"
        elif before is None and post.acknowledged_at is not None:
            name = "channel_post_acked"
        else:
            continue
        known[post.id] = post.acknowledged_at
        events.append({"event": name, "id": str(post.id), "data": json.dumps(post.model_dump(mode="json"))})
    return events


# An event per item not in `seen` (updated in place), in id order.
def _once_events(name: str, items: list[Pending], seen: set[int]) -> list[dict]:
    events = []
    for item in sorted(items, key=lambda i: i.id):
        if item.id in seen:
            continue
        seen.add(item.id)
        events.append({"event": name, "id": str(item.id), "data": json.dumps(item.model_dump(mode="json"))})
    return events


# Snapshot, then additions, removals and shipment changes over `polls` polls `poll_seconds` apart;
# then the stream ends and the client reconnects (with a fresh session token). Changes from before
# the stream opened are not sent: a connecting page loads its shipments fresh anyway.
async def notification_events(
    fetch: Callable[[], Awaitable[list[Pending]]],
    *,
    poll_seconds: float,
    polls: int,
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
    fetch_versions: Callable[[], Awaitable[Versions]] | None = None,
    fetch_posts: Callable[[], Awaitable[list[Post]]] | None = None,
    fetch_alerts: Callable[[], Awaitable[list[Pending]]] | None = None,
    fetch_reminders: Callable[[], Awaitable[list[Pending]]] | None = None,
) -> AsyncIterator[dict]:
    items = await fetch()
    yield {"event": "snapshot", "data": json.dumps([i.model_dump(mode="json") for i in items])}
    known = {i.id for i in items}
    versions = await fetch_versions() if fetch_versions else {}
    # Posts already there at connect are not announced: a page loads its channel fresh anyway.
    posts = {p.id: p.acknowledged_at for p in await fetch_posts()} if fetch_posts else {}
    # The alert and reminder sources only return what happened after the stream opened.
    seen_alerts: set[int] = set()
    seen_reminders: set[int] = set()
    for _ in range(polls):
        await sleep(poll_seconds)
        items = await fetch()
        current = {i.id: i for i in items}
        for update_id in sorted(current.keys() - known):
            yield {"event": "notification", "id": str(update_id), "data": json.dumps(current[update_id].model_dump(mode="json"))}
        for update_id in sorted(known - current.keys()):
            yield {"event": "removed", "id": str(update_id), "data": json.dumps({"id": update_id})}
        known = set(current)
        if fetch_versions:
            latest = await fetch_versions()
            for shipment_id in sorted(sid for sid, v in latest.items() if versions.get(sid) != v):
                yield {"event": "shipment_updated", "data": json.dumps({"shipment_id": shipment_id})}
            versions = latest
        if fetch_posts:
            for event in _post_events(await fetch_posts(), posts):
                yield event
        if fetch_alerts:
            for event in _once_events("memory_alert", await fetch_alerts(), seen_alerts):
                yield event
        if fetch_reminders:
            for event in _once_events("channel_post_reminder", await fetch_reminders(), seen_reminders):
                yield event
