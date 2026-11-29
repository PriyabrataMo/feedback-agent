"""
Email jobs: the outbox that turns "someone was invited" (or a notification, app/notifications) into one sent email,
even while the provider is down.

A job is written in the same transaction as the invite it is about, so the two exist together or not at all.
The worker (app/integrations/worker.py) claims due jobs with a lease, sends them, and on failure tries again
with backoff, like a delivery. The accept link carries a secret, so the job holds it sealed (SecretBox) and
drops it the moment the job is settled.

Delivery is at least once: a crash between the provider accepting a message and the job being marked sent
sends it again, which for an invitation is the better mistake than losing it. "Resend" makes a new invite and
so a new job; the limits below count jobs, so they cover Resend and inviting the same address again alike.

A notification job (`report`, `delivery_failed`, `mention`) holds no secret and no invite: its `data` is what the
email says. Its limits are its own, so a flood of reports can never hold back an invitation, and a notification over
them is dropped, not retried: the dashboard still shows what it was about.

The worker builds the org scope from the job row it just claimed, as it does for a session or a delivery.
"""

import json
import logging
import math
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from ..db import DuplicateKey, ScopedCollection, Tx
from ..integrations.queue import backoff
from ..state import Services
from ..tenancy.errors import RateLimited
from ..tenancy.ids import new_id
from ..tenancy.scope import OrgScope
from ..tenancy.secretbox import SecretBox, SecretError
from .invite import invite_email, link
from .notices import render
from .sender import EmailError

log = logging.getLogger("showbug.mail")

KIND: Final = "invite"
MAX_ATTEMPTS: Final = (
    6  # with backoff(): about 15 minutes of retries, then the invite shows "failed"
)
COOLDOWN: Final = timedelta(seconds=60)  # between two emails to one address
PER_ADDRESS_HOUR: Final = 5
PER_ORG_HOUR: Final = 50
NOTICES: Final = ("report", "delivery_failed", "mention")
NOTICES_PER_ADDRESS_HOUR: Final = 20
_HOUR: Final = timedelta(hours=1)
_SECRET: Final = ("token_enc",)


def _context(org_id: str, job_id: str) -> str:
    return f"{org_id}/{job_id}/invite"


def invite_job(
    box: SecretBox,
    org_id: str,
    invite: Mapping[str, Any],
    token: str,
    *,
    org: str,
    inviter: str,
    now: datetime,
) -> dict[str, Any]:
    job_id = new_id("eml")
    return {
        "_id": job_id,
        "kind": KIND,
        "key": f"invite:{invite['_id']}",  # unique: one email per invite
        "invite_id": invite["_id"],
        "to": invite["email_lc"],
        "token_enc": box.seal(token, context=_context(org_id, job_id)),
        "data": {
            "org": org,
            "inviter": inviter,
            "role": invite["role"],
            "expires_at": invite["expires_at"],
        },
        "status": "pending",
        "attempts": 0,
        "max_attempts": MAX_ATTEMPTS,
        "next_attempt_at": now,
        "lease_until": None,
        "lease_owner": None,
        "created_at": now,
        "updated_at": now,
    }


def _wait(delta: timedelta) -> RateLimited:
    return RateLimited("rate_limited", retry_after=max(1, math.ceil(delta.total_seconds())))


async def enqueue(tx: Tx, scope: OrgScope, job: Mapping[str, Any], now: datetime) -> None:
    """Insert the job in the caller's transaction, unless this address or this org was emailed too often."""
    jobs = tx.org(scope).coll("email_jobs")
    recent = await jobs.find(
        {"kind": KIND, "created_at": {"$gt": now - _HOUR}},
        limit=PER_ORG_HOUR,
        projection={"to": 1, "created_at": 1},
        sort=[("created_at", -1)],
    )
    mine = [row["created_at"] for row in recent if row["to"] == job["to"]]
    if mine and now - mine[0] < COOLDOWN:
        raise _wait(COOLDOWN - (now - mine[0]))
    if len(mine) >= PER_ADDRESS_HOUR:
        raise _wait(_HOUR - (now - mine[-1]))
    if len(recent) >= PER_ORG_HOUR:
        raise _wait(_HOUR - (now - recent[-1]["created_at"]))
    await jobs.insert_one(dict(job))


def notice_job(kind: str, key: str, to: str, data: Mapping[str, Any], now: datetime) -> dict:
    return {
        "_id": new_id("eml"),
        "kind": kind,
        "key": key[:200],
        "to": to,
        "data": dict(data),
        "status": "pending",
        "attempts": 0,
        "max_attempts": MAX_ATTEMPTS,
        "next_attempt_at": now,
        "lease_until": None,
        "lease_owner": None,
        "created_at": now,
        "updated_at": now,
    }


async def enqueue_notice(jobs: ScopedCollection, job: Mapping[str, Any], now: datetime) -> bool:
    """Queue a notification once per `key`. False when it repeats one, or its address had enough this hour."""
    recent = await jobs.count(
        {"to": job["to"], "kind": {"$in": list(NOTICES)}, "created_at": {"$gt": now - _HOUR}},
        limit=NOTICES_PER_ADDRESS_HOUR,
    )
    if recent >= NOTICES_PER_ADDRESS_HOUR:
        return False
    try:
        await jobs.insert_one(dict(job))
    except DuplicateKey:
        return False
    return True


# --- the worker's side ------------------------------------------------------------------------------


def _emit(outcome: str, doc: Mapping[str, Any], **fields: Any) -> None:
    log.info(
        json.dumps(
            {
                "msg": "email",
                "outcome": outcome,
                "job": doc["_id"],
                "kind": doc["kind"],
                "attempt": doc["attempts"],
                **fields,
            },
            default=str,
        )
    )


async def process(services: Services, doc: Mapping[str, Any], owner: str) -> None:
    """Send one claimed job and settle it: sent, tried again later, failed for good, or cancelled."""
    scope = OrgScope.of_row(doc)
    views = services.mongo.org(scope)
    now = services.clock.now()
    job = await views.coll("email_jobs").find_one({"_id": doc["_id"]}, reveal=_SECRET)
    if job is None or job["status"] != "running" or job["lease_owner"] != owner:
        return  # purged, or settled and re-leased while this worker was slow: it is not ours any more
    if job["kind"] != KIND:
        return await _send_notice(services, scope, doc, owner, job)
    live = await views.coll("invites").find_one(
        {"_id": job["invite_id"], "status": "pending", "expires_at": {"$gt": now}},
        projection={"_id": 1},
    )
    # Revoked, replaced, accepted or expired since it was queued: do not send a dead link.
    if live is None:
        await _close(services, scope, doc, owner, {"status": "cancelled"}, None)
        return _emit("cancelled", doc)
    try:
        token = services.secrets.open(job["token_enc"], context=_context(scope.org_id, job["_id"]))
        message = invite_email(
            to=job["to"], url=link(services.settings.dashboard_base_url, token), **job["data"]
        )
        message_id = await services.email.send(message)
    except SecretError:
        await _fail(
            services, scope, doc, owner, EmailError("link cannot be opened", retryable=False)
        )
    except EmailError as exc:
        await _fail(services, scope, doc, owner, exc)
    except Exception as exc:
        # A bug. It still counts as an attempt, so a bad job ends instead of being picked up for ever.
        log.exception("email job %s crashed", doc["_id"])
        error = EmailError(f"internal error: {type(exc).__name__}", retryable=True)
        await _fail(services, scope, doc, owner, error)
    else:
        done = {"status": "succeeded", "message_id": message_id, "last_error": None}
        ok = await _close(services, scope, doc, owner, done, {"email_status": "sent"})
        _emit("sent" if ok else "lease_lost", doc)


async def _send_notice(
    services: Services, scope: OrgScope, doc: Mapping[str, Any], owner: str, job: Mapping[str, Any]
) -> None:
    try:
        message_id = await services.email.send(render(job["kind"], job["to"], job["data"]))
    except EmailError as exc:
        await _fail(services, scope, doc, owner, exc)
    except Exception as exc:
        log.exception("email job %s crashed", doc["_id"])
        await _fail(
            services,
            scope,
            doc,
            owner,
            EmailError(f"internal error: {type(exc).__name__}", retryable=True),
        )
    else:
        done = {"status": "succeeded", "message_id": message_id, "last_error": None}
        ok = await _close(services, scope, doc, owner, done, None)
        _emit("sent" if ok else "lease_lost", doc)


async def _close(
    services: Services,
    scope: OrgScope,
    doc: Mapping[str, Any],
    owner: str,
    job: dict[str, Any],
    invite: dict[str, Any] | None,
) -> bool:
    """End the job, drop its sealed token and, in the same transaction, record the outcome on the invite."""
    now = services.clock.now()

    async def body(tx: Tx) -> bool:
        res = await (
            tx.org(scope)
            .coll("email_jobs")
            .update_one(
                {"_id": doc["_id"], "lease_owner": owner, "status": "running"},
                {
                    "$set": {
                        **job,
                        "lease_until": None,
                        "lease_owner": None,
                        "done_at": now,
                        "updated_at": now,
                    },
                    "$unset": {"token_enc": ""},
                },
            )
        )
        if res.matched == 0:
            return False  # the lease was lost: whoever holds it now decides the outcome
        if invite:
            await (
                tx.org(scope)
                .coll("invites")
                .update_one({"_id": doc["invite_id"]}, {"$set": invite})
            )
        return True

    return await services.mongo.transaction(body)


async def _fail(
    services: Services, scope: OrgScope, doc: Mapping[str, Any], owner: str, error: EmailError
) -> None:
    now = services.clock.now()
    attempts = doc["attempts"]
    if error.retryable and attempts < doc["max_attempts"]:
        res = await (
            services.mongo.org(scope)
            .coll("email_jobs")
            .update_one(
                {"_id": doc["_id"], "lease_owner": owner, "status": "running"},
                {
                    "$set": {
                        "status": "pending",
                        "next_attempt_at": now + timedelta(seconds=backoff(attempts)),
                        "last_error": error.reason,
                        "lease_until": None,
                        "lease_owner": None,
                        "updated_at": now,
                    }
                },
            )
        )
        return _emit("retry" if res.matched else "lease_lost", doc, error=error.reason)
    dead = {"status": "dead", "last_error": error.reason}
    invite = {"email_status": "failed"} if doc["kind"] == KIND else None
    ok = await _close(services, scope, doc, owner, dead, invite)
    _emit("dead" if ok else "lease_lost", doc, error=error.reason)
