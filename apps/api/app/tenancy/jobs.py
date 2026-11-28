"""
The worker's jobs besides deliveries and email: finalise a recording (app/tenancy/finalize.py), expire an
organisation's old sessions and purge one that was deleted (app/tenancy/lifecycle.py).

A job is a row in `jobs`. The worker claims it with a lease like a delivery (app/integrations/queue.py), and
settles it: done, put back for later, tried again with backoff, or dead after `max_attempts`. `key` is unique, so
the same work can be asked for any number of times by any worker and is queued once. A finalize job is written in
the transaction that ends its session, so a session never ends without one.
"""

import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from ..integrations.queue import backoff
from ..state import Services
from .ids import new_id
from .scope import OrgScope

log = logging.getLogger("showbug.jobs")

# A chunk's upload link lives 300 s (routes/sdk.py), so none can land later than this after the session ends.
FINALIZE_DELAY: Final = timedelta(minutes=5)
MAX_ATTEMPTS: Final = {"finalize": 8, "expire": 3, "purge_org": 12, "purge_project": 12}

# True: the job is done. False: there is more of it, so run it again now (a long purge goes in slices).
type Handler = Callable[[Services, Mapping[str, Any]], Awaitable[bool]]


class JobError(Exception):
    """A failure a handler expects. `message` is stored on the job and shown to operators: no tenant data."""

    def __init__(self, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.message, self.retryable = message, retryable


def new_job(
    kind: str,
    key: str,
    now: datetime,
    *,
    session_id: str | None = None,
    delay: timedelta = timedelta(0),
) -> dict[str, Any]:
    """The row, without its tenant ids: a scoped insert adds them, a system insert is given them."""
    doc: dict[str, Any] = {
        "_id": new_id("job"),
        "kind": kind,
        "key": key,
        "status": "pending",
        "attempts": 0,
        "max_attempts": MAX_ATTEMPTS[kind],
        "next_attempt_at": now + delay,
        "lease_until": None,
        "lease_owner": None,
        "created_at": now,
        "updated_at": now,
    }
    if session_id:
        doc["session_id"] = session_id
    return doc


def finalize_job(
    session_id: str, now: datetime, delay: timedelta = FINALIZE_DELAY
) -> dict[str, Any]:
    return new_job("finalize", f"finalize:{session_id}", now, session_id=session_id, delay=delay)


def expire_job(org_id: str, now: datetime) -> dict[str, Any]:
    return new_job("expire", f"expire:{org_id}:{now:%Y%m%d}", now)  # once a day


def purge_job(org_id: str, now: datetime) -> dict[str, Any]:
    return new_job(
        "purge_org", f"purge_org:{org_id}:{now:%Y%m%d}", now
    )  # again tomorrow if it failed


def purge_project_job(project_id: str, now: datetime) -> dict[str, Any]:
    """The job's row is the project's own (`project_id`), so its purge removes the row too, as an org's does."""
    return new_job("purge_project", f"purge_project:{project_id}:{now:%Y%m%d}", now)


# --- the worker's side ------------------------------------------------------------------------------


def _emit(outcome: str, doc: Mapping[str, Any], **fields: Any) -> None:
    log.info(
        json.dumps(
            {
                "msg": "job",
                "outcome": outcome,
                "kind": doc["kind"],
                "attempt": doc["attempts"],
                **fields,
            },
            default=str,
        )
    )


async def process(
    services: Services, doc: Mapping[str, Any], owner: str, handlers: Mapping[str, Handler]
) -> None:
    """Run one claimed job and settle it. The handler is looked up by kind."""
    try:
        done = await handlers[doc["kind"]](services, doc)
    except JobError as exc:
        return await _fail(services, doc, owner, exc)
    except Exception as exc:
        # A bug. It still counts as an attempt, so a bad job ends instead of being picked up for ever.
        log.exception("job %s crashed", doc["_id"])
        return await _fail(services, doc, owner, JobError(f"internal error: {type(exc).__name__}"))
    now = services.clock.now()
    if done:
        ok = await _settle(
            services,
            doc,
            owner,
            {"status": "succeeded", "done_at": now, "last_error": None},
        )
        # A purge deletes the org's (or project's) rows, this job's own among them: the row being gone is how it
        # succeeded.
        purge = doc["kind"] in ("purge_org", "purge_project")
        return _emit("done" if ok or purge else "lease_lost", doc)
    # More to do: back to the queue at once, without spending an attempt.
    ok = await _settle(
        services, doc, owner, {"status": "pending", "next_attempt_at": now}, spend=False
    )
    _emit("more" if ok else "lease_lost", doc)


async def _settle(
    services: Services,
    doc: Mapping[str, Any],
    owner: str,
    fields: dict[str, Any],
    *,
    spend: bool = True,
) -> bool:
    """Writes the outcome if this worker still holds the lease. False: it was lost, and the new holder decides."""
    now = services.clock.now()
    update: dict[str, Any] = {
        "$set": {**fields, "lease_until": None, "lease_owner": None, "updated_at": now}
    }
    if not spend:
        update["$inc"] = {"attempts": -1}
    res = await (
        services.mongo.org(OrgScope.of_row(doc))
        .coll("jobs")
        .update_one({"_id": doc["_id"], "lease_owner": owner, "status": "running"}, update)
    )
    return res.matched > 0


async def _fail(services: Services, doc: Mapping[str, Any], owner: str, error: JobError) -> None:
    now = services.clock.now()
    attempts = doc["attempts"]
    if error.retryable and attempts < doc["max_attempts"]:
        fields: dict[str, Any] = {
            "status": "pending",
            "next_attempt_at": now + timedelta(seconds=backoff(attempts)),
        }
    else:
        fields = {"status": "dead", "done_at": now}
    ok = await _settle(services, doc, owner, {**fields, "last_error": error.message[:300]})
    outcome = ("retry" if fields["status"] == "pending" else "dead") if ok else "lease_lost"
    _emit(outcome, doc, error=error.message)
