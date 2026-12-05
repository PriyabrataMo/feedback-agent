"""
What happens to a tenant's data over time, all of it done by the worker (docs/tenancy.md, "Tenant lifecycle and
deletion"):

  abandon  a session that never ended is marked `abandoned` once its deadline plus a grace has passed, and its
           recording is finalised like any other (app/tenancy/finalize.py)
  expire   an organisation's sessions older than its retention are deleted, objects first. The retention is the
           organisation's own (`orgs.retention_days`: 10, 15, 30, 45, 60 or 90, or up to 365 set by
           an operator), 90 when it has none
  purge    an organisation its owner deleted is purged once its grace period is over: every object under its
           prefix, then every row it owns. Until then an operator can bring it back (`restore-org`)

The `Scheduler` runs in every worker. It does not do the work: it asks for it by putting rows in the job queue
(app/tenancy/jobs.py), whose unique keys make any number of workers ask and the work be queued once, and whose
leases, retries and dead letters then apply. The handlers below are those jobs.
"""

import json
import logging
import time
from collections.abc import Awaitable, Container, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from ..config import (
    DEFAULT_RETENTION_DAYS,
    MAX_RETENTION_DAYS,
    MIN_RETENTION_DAYS,
    RETENTION_CHOICES,
)
from ..db import DuplicateKey, TenancyViolation, Tx
from ..state import Services
from . import audit
from .dashboard_auth import Actor, OrgAccess
from .errors import Invalid, NotFound
from .jobs import JobError, expire_job, finalize_job, purge_job
from .scope import OrgScope, ProjectScope
from .storage import TenantStorage

log = logging.getLogger("showbug.lifecycle")

# The owner can be wrong, or not the owner: this long after a deletion is requested the data still exists.
DELETION_GRACE: Final = timedelta(days=7)
# After a session's deadline `/end` is still accepted for an hour (routes/sdk.py END_GRACE), then it answers 410.
ABANDON_GRACE: Final = timedelta(hours=1)
EXPIRE_BATCH: Final = 50  # sessions deleted per round
EXPIRE_BUDGET: Final = 60.0  # seconds one run works before it hands the rest back to the queue
PAGE: Final = 200  # rows the scheduler reads at a time


# --- retention ---------------------------------------------------------------------------------------


def retention_days(org: Mapping[str, Any]) -> int:
    chosen = org.get("retention_days")
    if isinstance(chosen, bool) or not isinstance(chosen, int):
        return DEFAULT_RETENTION_DAYS
    return min(max(chosen, MIN_RETENTION_DAYS), MAX_RETENTION_DAYS)


def retention_hours(org: Mapping[str, Any]) -> int | None:
    """
    An operator's retention in hours, for the public demo's org only (`demo-setup`, docs/public-demo.md): shorter
    than any owner can choose. None for every other org.
    """
    hours = org.get("retention_hours")
    if isinstance(hours, bool) or not isinstance(hours, int) or hours < 1:
        return None
    return min(hours, MIN_RETENTION_DAYS * 24)


def retention_view(org: Mapping[str, Any]) -> dict[str, Any]:
    """What the dashboard's settings page needs: the value, the choices an owner has, whether an operator set one
    outside them (`custom`), and the grace period of a deletion (so the screen never states a number of its own)."""
    days = retention_days(org)
    return {
        "retentionDays": days,
        "choices": list(RETENTION_CHOICES),
        "custom": days not in RETENTION_CHOICES,
        "default": DEFAULT_RETENTION_DAYS,
        "deletionGraceDays": DELETION_GRACE.days,
    }


def _valid_days(days: object, allowed: Container[int]) -> int:
    if isinstance(days, bool) or not isinstance(days, int) or days not in allowed:
        raise Invalid("invalid_retention")
    return days


async def _store_retention(
    services: Services, scope: OrgScope, days: int, **who: Any
) -> dict[str, Any] | None:
    """Sets the org's retention and audits it in one transaction. None: there is no such organisation."""
    now = services.clock.now()

    async def body(tx: Tx) -> dict[str, Any] | None:
        orgs = tx.org(scope).coll("orgs")
        org = await orgs.find_one({})
        if org is None:
            return None
        await orgs.update_one({}, {"$set": {"retention_days": days, "updated_at": now}})
        await audit.record(
            tx,
            scope,
            action="org.retention_changed",
            at=now,
            meta={"days": days, "previous": retention_days(org)},
            **who,
        )
        return {**org, "retention_days": days}

    org = await services.mongo.transaction(body)
    return None if org is None else retention_view(org)


async def set_retention(
    services: Services, actor: Actor, access: OrgAccess, days: object
) -> dict[str, Any]:
    """The owner's choice: one of `RETENTION_CHOICES`, nothing else. Shortening it deletes sooner: the next run
    expires what is older."""
    chosen = _valid_days(days, RETENTION_CHOICES)
    view = await _store_retention(
        services, access.scope, chosen, actor_id=actor.user_id, via=actor.via
    )
    if view is None:
        raise NotFound()
    return view


async def operator_set_retention(
    services: Services, org_id: str, days: object
) -> dict[str, Any] | None:
    """Operator (`set-retention`): any whole number of days up to `MAX_RETENTION_DAYS`, for an organisation that asked
    for longer. The owner then sees it as custom and can only go back to one of the choices. None: no such org."""
    chosen = _valid_days(days, range(MIN_RETENTION_DAYS, MAX_RETENTION_DAYS + 1))
    return await _store_retention(
        services,
        OrgScope(org_id),
        chosen,
        actor_id="cli",
        actor_type="operator",
        via={"type": "operator", "id": "cli"},
    )


# --- deleting an organisation --------------------------------------------------------------------------


async def request_deletion(
    services: Services, actor: Actor, access: OrgAccess, confirm: object
) -> dict[str, Any]:
    """
    The owner's request. The org is marked `deleting` at once (the dashboard and the SDK stop seeing it) and
    purged after `DELETION_GRACE`. `confirm` must be the org's slug, typed: a copied request cannot delete the wrong one.
    """
    if confirm != access.org["slug"]:
        raise Invalid("confirmation_mismatch")
    now = services.clock.now()
    purge_after = now + DELETION_GRACE

    async def body(tx: Tx) -> bool:
        if not await tx.org(access.scope).mark_deleting(now=now):
            return False
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="org.deletion_requested",
            at=now,
            meta={"purge_after": purge_after},
        )
        return True

    if not await services.mongo.transaction(body):
        raise NotFound()  # it was already being deleted
    # The org's own audit log goes with the org, so the record that outlives it is this line.
    log.info(
        json.dumps(
            {
                "msg": "org deletion requested",
                "org": access.scope.org_id,
                "by": actor.user_id,
                "purge_after": purge_after,
            },
            default=str,
        )
    )
    return {"status": "deleting", "purgeAfter": purge_after}


async def cancel_deletion(services: Services, org_id: str) -> bool:
    """Operator (`restore-org`): an organisation comes back if its purge has not run. False: it is not deleting."""
    now = services.clock.now()
    res = await (
        services.mongo.system("operator_orgs")
        .coll("orgs")
        .update_one(
            {"_id": org_id, "status": "deleting"},
            {"$set": {"status": "active", "updated_at": now}, "$unset": {"deleting_at": ""}},
        )
    )
    if res.matched:
        await audit.record(
            services.mongo,
            OrgScope(org_id),
            actor_id="cli",
            actor_type="operator",
            action="org.deletion_cancelled",
            at=now,
        )
    return res.matched > 0


# --- the jobs ----------------------------------------------------------------------------------------


async def _storage_call[T](what: str, call: Awaitable[T]) -> T:
    try:
        return await call
    except TenancyViolation:
        raise  # a row that points outside its own tenant is a bug, not an outage
    except Exception as exc:
        log.exception("could not remove the objects of %s", what)
        raise JobError("storage is unavailable") from exc


async def _erase(services: Services, scope: OrgScope, rows: Sequence[Mapping[str, Any]]) -> int:
    """Deletes these sessions: their objects first, then in one transaction their rows, comments and delivery logs."""
    objects = 0
    for row in rows:
        storage = TenantStorage(services.storage, ProjectScope(scope.org_id, row["project_id"]))
        objects += await _storage_call(f"session {row['_id']}", storage.purge(f"{row['prefix']}/"))
    by_project: dict[str, list[str]] = {}
    for row in rows:
        by_project.setdefault(row["project_id"], []).append(row["_id"])

    async def body(tx: Tx) -> None:
        for project_id, ids in by_project.items():
            views = tx.project(ProjectScope(scope.org_id, project_id))
            await views.coll("deliveries").delete_many({"session_id": {"$in": ids}})
            await views.coll("comments").delete_many({"session_id": {"$in": ids}})
            await views.coll("sessions").delete_many({"_id": {"$in": ids}})

    await services.mongo.transaction(body)
    return objects


def _switched_off(services: Services) -> JobError | None:
    """A job queued before `LIFECYCLE=off` does not run: it fails, and is tried again when the switch is back on."""
    return None if services.settings.lifecycle else JobError("lifecycle jobs are switched off")


async def expire(services: Services, doc: Mapping[str, Any]) -> bool:
    """The `expire` job: delete the org's sessions older than its retention, a slice at a time."""
    if off := _switched_off(services):
        raise off
    scope = OrgScope.of_row(doc)
    org = await services.mongo.org(scope).coll("orgs").find_one({})
    if org is None or org["status"] != "active":
        return True
    days = retention_days(org)
    hours = retention_hours(org)
    cutoff = services.clock.now() - (timedelta(hours=hours) if hours else timedelta(days=days))
    sessions = services.mongo.org(scope).coll("sessions")
    stop = time.monotonic() + EXPIRE_BUDGET
    erased = objects = 0
    more = False
    while True:
        # Not `active`: a live one is abandoned first, and expires on a later day.
        rows = await sessions.find(
            {"started_at": {"$lt": cutoff}, "status": {"$ne": "active"}},
            limit=EXPIRE_BATCH,
            sort=[("started_at", 1)],
            projection={"_id": 1, "project_id": 1, "prefix": 1},
        )
        if not rows:
            break
        objects += await _erase(services, scope, rows)
        erased += len(rows)
        if len(rows) < EXPIRE_BATCH:
            break
        if time.monotonic() > stop:
            more = True
            break
    if erased:
        await audit.record(
            services.mongo,
            scope,
            actor_id="retention",
            actor_type="system",
            action="sessions.expired",
            at=services.clock.now(),
            meta={
                "count": erased,
                "objects": objects,
                **({"retention_hours": hours} if hours else {"retention_days": days}),
            },
        )
    return not more


async def purge_org(services: Services, doc: Mapping[str, Any]) -> bool:
    """The `purge_org` job: every object under the org's prefix, then every row it owns, the org's own last."""
    if off := _switched_off(services):
        raise off
    scope = OrgScope.of_row(doc)
    org = await services.mongo.org(scope).coll("orgs").find_one({})
    if org is None or org["status"] != "deleting":
        return True  # already gone, or an operator brought it back
    storage = TenantStorage(services.storage, scope)
    objects = await _storage_call(f"org {scope.org_id}", storage.purge())
    rows = await services.mongo.org(scope).purge_all()
    log.info(
        json.dumps({"msg": "org purged", "org": scope.org_id, "objects": objects, "rows": rows})
    )
    return True


# --- asking for the work -----------------------------------------------------------------------------


async def _queue(services: Services, door: str, row: Mapping[str, Any], job: dict[str, Any]) -> int:
    """Puts the job on the queue under a system door. 0 when it is already there: the key is unique."""
    try:
        await services.mongo.system(door).coll("jobs").insert_one({**job, **row})
    except DuplicateKey:
        return 0
    return 1


async def abandon_stale(services: Services, now: datetime) -> int:
    """Marks sessions whose deadline and grace have passed `abandoned`, each with its finalize job in one transaction."""
    door = services.mongo.system("session_sweeper")
    stale = await door.coll("sessions").find(
        {"status": "active", "deadline_at": {"$lt": now - ABANDON_GRACE}},
        limit=PAGE,
        projection={"_id": 1, "org_id": 1, "project_id": 1, "deadline_at": 1},
    )
    abandoned = 0
    for row in stale:

        async def body(tx: Tx, row: Mapping[str, Any] = row) -> bool:
            sweeper = tx.system("session_sweeper")
            res = await sweeper.coll("sessions").update_many(
                {"_id": row["_id"], "status": "active"},
                {"$set": {"status": "abandoned", "ended_at": row["deadline_at"]}},
            )
            if not res.matched:
                return False  # it ended after all
            # No delay: its last upload link expired long ago.
            job = finalize_job(row["_id"], now, delay=timedelta(0))
            await sweeper.coll("jobs").insert_one(
                {**job, "org_id": row["org_id"], "project_id": row["project_id"]}
            )
            return True

        abandoned += await services.mongo.transaction(body)
    return abandoned


async def queue_purges(services: Services, now: datetime) -> int:
    due = await (
        services.mongo.system("purge_discovery")
        .coll("orgs")
        .find(
            {"status": "deleting", "deleting_at": {"$lte": now - DELETION_GRACE}},
            limit=PAGE,
            projection={"_id": 1},
        )
    )
    return sum(
        [
            await _queue(
                services, "purge_discovery", {"org_id": r["_id"]}, purge_job(r["_id"], now)
            )
            for r in due
        ]
    )


async def queue_expiry(services: Services, now: datetime) -> int:
    orgs = services.mongo.system("purge_discovery").coll("orgs")
    queued, last = 0, ""
    while True:
        page = await orgs.find(
            {"status": "active", "_id": {"$gt": last}},
            limit=PAGE,
            sort=[("_id", 1)],
            projection={"_id": 1},
        )
        for row in page:
            queued += await _queue(
                services, "purge_discovery", {"org_id": row["_id"]}, expire_job(row["_id"], now)
            )
        if len(page) < PAGE:
            return queued
        last = page[-1]["_id"]


async def queue_hourly_expiry(services: Services, now: datetime) -> int:
    """The orgs whose retention is in hours (the public demo's) expire every hour, not once a day."""
    found = await (
        services.mongo.system("purge_discovery")
        .coll("orgs")
        .find(
            {"status": "active", "retention_hours": {"$exists": True}},
            limit=PAGE,
            projection={"_id": 1},
        )
    )
    return sum(
        [
            await _queue(
                services,
                "purge_discovery",
                {"org_id": r["_id"]},
                expire_job(r["_id"], now, hourly=True),
            )
            for r in found
        ]
    )


class Scheduler:
    """Asks for the lifecycle work that is due. One per worker process, ticked every few minutes."""

    def __init__(self, services: Services):
        self._services = services
        self._expired_on: str | None = None

    async def tick(self) -> int:
        """How many jobs this put on the queue. Expiry is asked for once a day: its keys carry the date."""
        services, now = self._services, self._services.clock.now()
        queued = (
            await abandon_stale(services, now)
            + await queue_purges(services, now)
            + await queue_hourly_expiry(services, now)
        )
        if (today := f"{now:%Y%m%d}") != self._expired_on:
            queued += await queue_expiry(services, now)
            self._expired_on = today
        return queued
