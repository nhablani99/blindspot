"""The live notification feed as a sequence of server-sent events, independent of HTTP and the database.

    snapshot      every pending update, sent first, so a (re)connecting page replaces what it shows
    notification  one update that became pending since the last poll; id is the update id
    removed       {"id": n} for an update that stopped being pending (reviewed here or in another tab)
    shipment_updated  {"shipment_id": n} for a shipment that changed since the last poll (an accepted
                  update adds a timeline event and may change its fields), or one that is new

New updates are found by polling rather than in-process pub/sub or LISTEN/NOTIFY: it works across
several API workers and whichever process ran intake, at the cost of one indexed query per open
page per poll. LISTEN/NOTIFY can replace fetch() later without changing these events.
"""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

import anyio


class Pending(Protocol):
    id: int

    # The item as JSON-ready data.
    def model_dump(self, *, mode: str) -> dict: ...


# Each shipment's version (anything that changes when an accepted update lands on it), by shipment id.
Versions = dict[int, tuple]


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
) -> AsyncIterator[dict]:
    items = await fetch()
    yield {"event": "snapshot", "data": json.dumps([i.model_dump(mode="json") for i in items])}
    known = {i.id for i in items}
    versions = await fetch_versions() if fetch_versions else {}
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
