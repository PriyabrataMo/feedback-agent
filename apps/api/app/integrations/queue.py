"""
The deliveries collection is both the outbox and the queue (design: .audit/integrations-status.md,
docs/integrations.md). Rows are written in the transaction that ends a session; workers claim them with
one atomic update that takes a lease, so any number of workers can share the queue and a worker that
dies just lets its lease run out.
"""

import hashlib
import random
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from ..db import Mongo
from ..tenancy.ids import new_id

MAX_ATTEMPTS: Final = 12
PERMANENT_ATTEMPTS: Final = 3  # a 4xx that is not 408/425/429 is tried this often, then dead
LEASE: Final = timedelta(minutes=5)
BASE_DELAY: Final = 30.0
MAX_DELAY: Final = 6 * 3600.0
TRACKERS: Final = ("linear", "github")


def backoff(
    attempt: int, retry_after: float | None = None, rng: random.Random | None = None
) -> float:
    """Seconds before the next try: full jitter between 30s and min(6h, 30s * 2^(attempt-1))."""
    if retry_after is not None:
        return min(max(retry_after, 1.0), MAX_DELAY)
    ceiling = min(MAX_DELAY, BASE_DELAY * 2 ** max(attempt - 1, 0))
    return (rng or random).uniform(BASE_DELAY, max(ceiling, BASE_DELAY))


def event_id(session_id: str, event: str, source: str = "") -> str:
    """Stable per session and event (and source tracker), so every retry and endpoint sees one id."""
    return "evt_" + hashlib.sha256(f"{session_id}:{event}:{source}".encode()).hexdigest()[:16]


def wants(destination: Mapping[str, Any], event: str) -> bool:
    """Whether a destination is sent this event. A paused one is: its deliveries wait until it is resumed."""
    if destination.get("status") not in ("active", "paused"):
        return False
    if destination["kind"] in (*TRACKERS, "slack"):
        return event == "session.completed"
    return event in ((destination.get("config") or {}).get("events") or ())


def new_delivery(
    destination: Mapping[str, Any],
    session_id: str,
    event: str,
    now: datetime,
    data: Mapping[str, Any] | None = None,
    source: str = "",
) -> dict[str, Any]:
    """`source` is the tracker destination a ticket.created event is about (one event per tracker)."""
    doc: dict[str, Any] = {
        "_id": new_id("dlv"),
        "session_id": session_id,
        "destination_id": destination["_id"],
        "kind": destination["kind"],
        "event": event,
        "event_id": event_id(session_id, event, source),
        "key": ":".join(filter(None, (destination["_id"], session_id, event, source))),
        "status": "pending",
        "attempts": 0,
        "max_attempts": MAX_ATTEMPTS,
        "next_attempt_at": now,
        "lease_until": None,
        "lease_owner": None,
        "created_at": now,
        "updated_at": now,
    }
    if data:
        doc["data"] = dict(data)
    return doc


class Queue:
    """The claim, lease and release logic for deliveries; the mail worker reuses it for `email_jobs`."""

    def __init__(
        self,
        mongo: Mongo,
        purpose: str = "delivery_queue",
        collection: str = "deliveries",
        *,
        max_attempts: int | Mapping[str, int] | None = MAX_ATTEMPTS,
    ):
        """
        `max_attempts`: a lease that ran out on the last attempt is not taken again (None: no limit; a mapping:
        the limit of each `kind`, as the `jobs` queue keeps one per kind).
        """
        self._rows = mongo.system(purpose).coll(collection)
        self._max = max_attempts

    def _expired(self, now: datetime, *, exhausted: bool) -> dict[str, Any]:
        """Running rows whose lease ran out: the job timed out or its worker died before it settled the row."""
        rows: dict[str, Any] = {"status": "running", "lease_until": {"$lt": now}}
        op = "$gte" if exhausted else "$lt"
        if isinstance(self._max, Mapping):
            rows["$or"] = [{"kind": kind, "attempts": {op: n}} for kind, n in self._max.items()]
        elif self._max is not None:
            rows["attempts"] = {op: self._max}
        return rows

    async def claim(
        self, owner: str, now: datetime, where: Mapping[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """`where` narrows what may be claimed (the mail worker takes invitations before notifications)."""
        due = {
            "$or": [
                {"status": "pending", "next_attempt_at": {"$lte": now}},
                self._expired(now, exhausted=False),
            ]
        }
        return await self._rows.find_one_and_update(
            {**due, **(where or {})},
            {
                "$set": {
                    "status": "running",
                    "lease_until": now + LEASE,
                    "lease_owner": owner,
                    "updated_at": now,
                },
                "$inc": {"attempts": 1},
            },
            sort=[("next_attempt_at", 1)],
        )

    async def sweep_exhausted(
        self, now: datetime, message: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Rows whose last attempt never settled become `dead`, as a failed last attempt would. Returns them."""
        if self._max is None:
            return []
        swept: list[dict[str, Any]] = []
        for _ in range(limit):
            row = await self._rows.find_one_and_update(
                self._expired(now, exhausted=True),
                {
                    "$set": {
                        "status": "dead",
                        "done_at": now,
                        "last_error": message,
                        "lease_until": None,
                        "lease_owner": None,
                        "updated_at": now,
                    }
                },
            )
            if row is None:
                break
            swept.append(row)
        return swept

    async def release(self, owner: str, ids: list[str], now: datetime) -> int:
        """Shutdown: hand unfinished jobs back at once instead of waiting for their leases."""
        if not ids:
            return 0
        res = await self._rows.update_many(
            {"_id": {"$in": ids}, "lease_owner": owner, "status": "running"},
            {
                "$set": {
                    "status": "pending",
                    "next_attempt_at": now,
                    "lease_until": None,
                    "lease_owner": None,
                    "updated_at": now,
                }
            },
        )
        return res.modified

    async def stats(self, now: datetime) -> dict[str, Any]:
        due = await self._rows.count({"status": "pending", "next_attempt_at": {"$lte": now}})
        oldest = await self._rows.find_one(
            {"status": "pending", "next_attempt_at": {"$lte": now}},
            projection={"next_attempt_at": 1},
            sort=[("next_attempt_at", 1)],
        )
        lag = (now - oldest["next_attempt_at"]).total_seconds() if oldest else 0.0
        # A failed "Test connection" is logged as a dead row too; it is not a delivery anyone is missing.
        dead = await self._rows.count({"status": "dead", "test": {"$ne": True}})
        return {"due": due, "oldestDueSeconds": round(lag, 1), "dead": dead}


async def tracker_tickets_waiting(views: Any, destination: Mapping[str, Any]) -> list[str]:
    """The sessions whose ticket this tracker destination has not sent yet (before its deliveries are cancelled)."""
    if destination["kind"] not in TRACKERS:
        return []
    rows = await views.coll("deliveries").find(
        {"destination_id": destination["_id"], "event": "session.completed", "status": "pending"},
        limit=1000,
        projection={"session_id": 1},
    )
    return [r["session_id"] for r in rows]


async def tickets_left_behind(views: Any, session_ids: Iterable[str]) -> None:
    """
    Tracker deliveries of these sessions were cancelled (their destination is gone). A ticket still `pending` with
    no other tracker delivery on its way would read "being drafted" for ever, with no retry: it is `skipped`, so
    the session page offers the trackers connected now.
    """
    for session_id in set(session_ids):
        on_its_way = await views.coll("deliveries").find_one(
            {
                "session_id": session_id,
                "kind": {"$in": list(TRACKERS)},
                "event": "session.completed",
                "status": {"$in": ["pending", "running"]},
            },
            projection={"_id": 1},
        )
        if on_its_way is None:
            await views.coll("sessions").update_one(
                {"_id": session_id, "ticket_status": "pending"},
                {"$set": {"ticket_status": "skipped"}},
            )
