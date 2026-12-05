"""
Session storage for the SDK routes. A dashboard project's sessions live in MongoDB (`MongoSessions`), so
ending one and queueing its deliveries is one transaction: the transactional outbox. The built-in dev
project (no org) keeps the sqlite store (`LocalSessions`).
"""

import logging
from datetime import datetime, timedelta
from typing import Any, Protocol

from ..db import DuplicateKey, Mongo
from ..integrations.queue import TRACKERS, new_delivery, wants
from ..sessions import Session, SessionStore, is_empty_report
from . import jobs
from . import usage as metering
from .scope import OrgScope, ProjectScope

log = logging.getLogger("showbug.sessions")

MAX_DESTINATIONS = 20
COUNTERS = ("event_segments", "media_urls", "realtime_calls", "media_bytes", "event_bytes")


def iso(value: datetime | str | None) -> str | None:
    if value is None or isinstance(value, str):
        return value
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def session_of(row: dict[str, Any]) -> Session:
    return Session(
        id=row["_id"],
        project_id=row["project_id"],
        status=row["status"] if row["status"] != "cancelled" else "abandoned",
        url=row.get("url") or "",
        user_agent=row.get("user_agent") or "",
        end_user=row.get("end_user"),
        realtime_provider=row.get("realtime_provider") or "",
        started_at=iso(row["started_at"]) or "",
        ended_at=iso(row.get("ended_at")),
        prefix=row["prefix"],
        transcript=row.get("transcript") or [],
        context=row.get("context"),
        usage=row.get("usage"),
        ticket_status=row.get("ticket_status"),
        ticket_url=row.get("ticket_url"),
        ticket_external_id=row.get("ticket_external_id"),
        ticket_error=row.get("ticket_error"),
        ticket_skip_reason=row.get("ticket_skip_reason"),
        summary=row.get("summary"),
        repro_steps=row.get("repro_steps"),
        ticket_draft=row.get("ticket_draft"),
        triage=row.get("triage") or "new",
        assignee_id=row.get("assignee_id"),
        priority=row.get("priority"),
        env=row.get("env"),
        final=row.get("final"),
    )


class Recordings(Protocol):
    async def create(
        self,
        *,
        id: str,
        url: str,
        user_agent: str,
        end_user: dict | None,
        realtime_provider: str,
        env: dict | None = None,
        extra: dict | None = None,
    ) -> Session: ...
    async def delete(self, id: str) -> None: ...
    async def get(self, id: str) -> Session | None: ...
    async def recent_count(self, since: timedelta) -> int: ...
    async def org_count(self, since: timedelta) -> int: ...
    async def platform_count(self, since: timedelta) -> int: ...
    async def address_count(self, subject: str, since: timedelta) -> int: ...
    async def claim_address(self, subject: str, limit: int) -> bool: ...
    async def count_up(self, id: str, counter: str, limit: int, by: int = 1) -> bool: ...
    async def end(
        self,
        id: str,
        *,
        transcript: list[dict],
        context: dict | None,
        usage: dict | None,
        sig: dict | None = None,
    ) -> bool: ...


class MongoSessions:
    def __init__(
        self,
        mongo: Mongo,
        scope: ProjectScope,
        now: datetime,
        max_seconds: int,
        org: OrgScope | None = None,
    ):
        self._mongo, self._scope, self._now, self._max = mongo, scope, now, max_seconds
        self._rows = mongo.project(scope).coll("sessions")
        self._org_rows = mongo.org(org).coll("sessions") if org else None

    async def create(
        self,
        *,
        id: str,
        url: str,
        user_agent: str,
        end_user: dict | None,
        realtime_provider: str,
        env: dict | None = None,
        extra: dict | None = None,
    ) -> Session:
        row: dict[str, Any] = {
            "_id": id,
            "prefix": self._scope.session_prefix(id),
            "status": "active",
            "started_at": self._now,
            "deadline_at": self._now + timedelta(seconds=self._max),
            "ended_at": None,
            "url": url,
            "user_agent": user_agent,
            "end_user": end_user,
            "realtime_provider": realtime_provider,
            "transcript": [],
            "context": None,
            "usage": None,
            "event_segments": 0,
            "media_urls": 0,
            "realtime_calls": 0,
            "media_bytes": 0,
            "event_bytes": 0,
        }
        if env:
            row["env"] = env
        if extra:  # a demo session's marks (routes/sdk.py): never one of the fields above
            row |= {k: v for k, v in extra.items() if k not in row}
        await self._rows.insert_one(row)
        return session_of({**row, "project_id": self._scope.project_id})

    async def delete(self, id: str) -> None:
        await self._rows.delete_one({"_id": id, "status": "active"})

    async def get(self, id: str) -> Session | None:
        row = await self._rows.find_one({"_id": id})
        return session_of(row) if row else None

    async def recent_count(self, since: timedelta) -> int:
        return await self._rows.count({"started_at": {"$gte": self._now - since}})

    async def org_count(self, since: timedelta) -> int:
        """Sessions the whole organisation started since then (all its projects)."""
        if self._org_rows is None:
            raise RuntimeError("these sessions were opened without an organisation scope")
        return await self._org_rows.count({"started_at": {"$gte": self._now - since}})

    async def platform_count(self, since: timedelta) -> int:
        """
        Sessions every organisation started since then: the platform's spend ceiling counts these. The public demo's
        are not counted: they have a ceiling of their own, so demo traffic can never refuse a customer.
        """
        sessions = self._mongo.system("session_budget").coll("sessions")
        return await sessions.count(
            {"started_at": {"$gte": self._now - since}, "demo": {"$ne": True}}
        )

    async def address_count(self, subject: str, since: timedelta) -> int:
        """This project's sessions started since then from one client address (its hash, kept on demo sessions)."""
        return await self._rows.count(
            {"started_at": {"$gte": self._now - since}, "ip_hash": subject}
        )

    async def claim_address(self, subject: str, limit: int) -> bool:
        """
        Takes one of the `limit` session starts this client address may make this hour (a `usage_counters`
        row of kind `ip_hour`, which the TTL index drops). One conditional upsert, so two requests racing
        for the last slot cannot both win: a full row does not match, the upsert then tries to insert the
        same `_id`, and the duplicate key says "no".
        """
        if limit <= 0:
            return False
        bucket = self._now.strftime("%Y%m%d%H")
        first_use = {
            "kind": "ip_hour",
            "bucket": bucket,
            "subject": subject,
            "expires_at": self._now + timedelta(hours=2),
        }
        counters = self._mongo.project(self._scope).coll("usage_counters")
        try:
            await counters.update_one(
                {
                    "_id": f"{self._scope.project_id}:ip_hour:{bucket}:{subject}",
                    "count": {"$lt": limit},
                },
                {"$inc": {"count": 1}, "$setOnInsert": first_use},
                upsert=True,
            )
        except DuplicateKey:
            return False
        return True

    async def count_up(self, id: str, counter: str, limit: int, by: int = 1) -> bool:
        """
        Adds `by` to a per-session counter unless that would pass `limit`, in one atomic update. A session
        from before the counter existed counts from 0.
        """
        if counter not in COUNTERS:
            raise ValueError(f"unknown counter {counter!r}")
        if by > limit:
            return False
        row = await self._rows.find_one_and_update(
            {"_id": id, "$or": [{counter: {"$exists": False}}, {counter: {"$lte": limit - by}}]},
            {"$inc": {counter: by}},
            projection={"_id": 1},
        )
        return row is not None

    async def end(
        self,
        id: str,
        *,
        transcript: list[dict],
        context: dict | None,
        usage: dict | None,
        sig: dict | None = None,
    ) -> bool:
        """
        Mark the session ended and queue one delivery per active destination, atomically. A session that
        reported nothing (`is_empty_report`) is ended and kept, but queues nothing: its `ticket_status` is
        `skipped` with `ticket_skip_reason` "empty", so no tracker or webhook is sent a blank report.
        `sig` is its failing request and console error (app/insights/fingerprint.py), for the trends.
        """
        now = self._now
        empty = is_empty_report(transcript, context)

        async def body(tx: Any) -> bool:
            views = tx.project(self._scope)
            destinations = await views.coll("destinations").find(
                {"status": {"$in": ["active", "paused"]}}, limit=MAX_DESTINATIONS
            )
            targets = [] if empty else [d for d in destinations if wants(d, "session.completed")]
            trackers = any(d["kind"] in TRACKERS for d in targets)
            # The row as it was: its voice call and stored bytes decide what usage the end records.
            before = await views.coll("sessions").find_one_and_update(
                {"_id": id, "status": "active"},
                {
                    "$set": {
                        "status": "ended",
                        "ended_at": now,
                        "transcript": transcript,
                        "context": context,
                        "usage": usage,
                        "ticket_status": "pending" if trackers else "skipped",
                        **({"ticket_skip_reason": "empty"} if empty else {}),
                        **({"sig": sig} if sig else {}),
                    }
                },
                after=False,
                projection={"realtime_calls": 1, "media_bytes": 1, "event_bytes": 1, "demo": 1},
            )
            if before is None:
                return False
            await metering.session_ended(tx, self._scope, before, at=now, empty=empty, usage=usage)
            if empty:
                log.info("session %s ended with nothing reported: no delivery queued", id)
            for destination in targets:
                await views.coll("deliveries").insert_one(
                    new_delivery(destination, id, "session.completed", now)
                )
            # The recording becomes two objects once its last chunk can no longer arrive (tenancy/finalize.py).
            await views.coll("jobs").insert_one(jobs.finalize_job(id, now))
            return True

        return await self._mongo.transaction(body)


class LocalSessions:
    """The dev project's sqlite store behind the same async interface."""

    def __init__(self, store: SessionStore, project_id: str, prefix_base: str):
        self._store, self._project_id, self._base = store, project_id, prefix_base

    async def create(
        self,
        *,
        id: str,
        url: str,
        user_agent: str,
        end_user: dict | None,
        realtime_provider: str,
        env: dict | None = None,
        extra: dict | None = None,
    ) -> Session:
        return self._store.create(
            id=id,
            project_id=self._project_id,
            url=url,
            user_agent=user_agent,
            end_user=end_user,
            realtime_provider=realtime_provider,
            prefix=f"{self._base}/{id}",
        )

    async def delete(self, id: str) -> None:
        self._store.delete(id)

    async def get(self, id: str) -> Session | None:
        return self._store.get(id)

    async def recent_count(self, since: timedelta) -> int:
        return self._store.recent_count(self._project_id, since)

    # The built-in dev project belongs to no organisation and has no client addresses worth telling
    # apart (development only), so only its own per-hour and per-month limits apply.
    async def org_count(self, since: timedelta) -> int:
        return 0

    async def platform_count(self, since: timedelta) -> int:
        return 0

    async def address_count(self, subject: str, since: timedelta) -> int:
        return 0

    async def claim_address(self, subject: str, limit: int) -> bool:
        return True

    async def count_up(self, id: str, counter: str, limit: int, by: int = 1) -> bool:
        return self._store.count_up(id, counter, limit, by)

    async def end(
        self,
        id: str,
        *,
        transcript: list[dict],
        context: dict | None,
        usage: dict | None,
        sig: dict | None = None,
    ) -> bool:
        return self._store.end(id, transcript=transcript, context=context, usage=usage) is not None


def recordings_for(state: Any, project: Any) -> Recordings:
    """Mongo for an organisation's project, sqlite for the built-in dev project."""
    services = getattr(state, "services", None)
    if project.org_id and services is not None:
        return MongoSessions(
            services.mongo,
            ProjectScope(project.org_id, project.id),
            services.clock.now(),
            project.max_session_seconds,
            org=OrgScope(project.org_id),
        )
    base = f"{project.org_id}/{project.id}" if project.org_id else project.id
    return LocalSessions(state.store, project.id, base)
