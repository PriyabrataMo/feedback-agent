"""
Making a create safe to retry. A client that sends `Idempotency-Key: <k>` with a create gets one resource
however often the request is repeated: the first call does the work and records its answer, later calls with
the same key and the same request get that answer back (the route marks it `Idempotent-Replayed: true`).

  same key, same request      the recorded answer, no second resource
  same key, other request     422 `idempotency_key_reused`: the key belongs to a different request
  same key, still running     409 `idempotency_in_progress`: ask again in a moment

A key is private to the caller within one org. A failed request records nothing, so retrying it runs it again.
A request that dies mid-way leaves a claim that expires after `LEASE`, which frees the key.

Answers are kept for `TTL`. A one-time secret in an answer (an invite link, a webhook's signing secret) is never
kept, so a replay omits it: the client that lost the first answer asks for a new secret instead.
"""

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, Final

from pydantic import TypeAdapter

from ..db import DuplicateKey
from ..state import Services
from .dashboard_auth import Actor, OrgAccess
from .errors import Conflict, Invalid

TTL: Final = timedelta(hours=24)
LEASE: Final = timedelta(minutes=10)
_KEY: Final = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
# What FastAPI serialises a route's `dict[str, Any]` answer with, so a replay is the first answer to the byte.
_ANSWER: Final = TypeAdapter(dict[str, Any])


def check_key(value: str) -> str:
    if _KEY.fullmatch(value) is None:
        raise Invalid("invalid_idempotency_key")
    return value


def claim_id(org_id: str, user_id: str, key: str) -> str:
    """
    Where a key's record lives. `_id` is unique across the whole collection, not per org, so the org is part
    of it: one person's script that reuses a key in two orgs must not find the other org's record.
    """
    return hashlib.sha256(f"{org_id}\0{user_id}\0{key}".encode()).hexdigest()


def request_fingerprint(method: str, path: str, body: dict[str, Any]) -> str:
    """What makes two requests 'the same': the verb, the path and the JSON body, however it was formatted."""
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{method} {path}\n{text}".encode()).hexdigest()


async def run(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    *,
    key: str | None,
    fingerprint: str,
    fn: Callable[[], Awaitable[dict[str, Any]]],
    redact: tuple[str, ...] = (),
) -> tuple[dict[str, Any], bool]:
    """`(answer, replayed)`. With no key this is just `fn()`."""
    if key is None:
        return await fn(), False
    claim = claim_id(access.scope.org_id, actor.user_id, check_key(key))
    now = services.clock.now()
    ledger = services.mongo.org(access.scope).coll("idempotency_keys")
    try:
        await ledger.insert_one(
            {
                "_id": claim,
                "fingerprint": fingerprint,
                "status": "pending",
                "created_at": now,
                "expires_at": now + LEASE,
            }
        )
    except DuplicateKey:
        return await _recorded(ledger, claim, fingerprint), True
    try:
        answer = await fn()
    except Exception:
        await ledger.delete_one({"_id": claim})
        raise
    kept = _ANSWER.dump_json({k: v for k, v in answer.items() if k not in redact}).decode()
    await ledger.update_one(
        {"_id": claim},
        {"$set": {"status": "complete", "body": kept, "expires_at": services.clock.now() + TTL}},
    )
    return answer, False


async def _recorded(ledger: Any, claim: str, fingerprint: str) -> dict[str, Any]:
    row = await ledger.find_one({"_id": claim})
    if row is None:  # the claim expired between our insert and this read
        raise Conflict("idempotency_in_progress", headers={"Retry-After": "1"})
    if row["fingerprint"] != fingerprint:
        raise Invalid("idempotency_key_reused")
    if row["status"] != "complete":
        raise Conflict("idempotency_in_progress", headers={"Retry-After": "1"})
    recorded: dict[str, Any] = json.loads(row["body"])
    return recorded
