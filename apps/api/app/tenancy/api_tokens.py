"""
API tokens: how an owner or admin gives a machine (a CLI, CI, an AI agent) its own credential.

A token belongs to one org and the user who made it. It carries scopes (app/tenancy/scopes.py) and an expiry,
and is shown once: only the SHA-256 of the secret is stored, so nobody, including us, can read one back. Making,
listing and revoking tokens needs a signed-in admin (the routes take no token credential), so a token can never
mint another. Using one is `dashboard_auth.authenticate`.

Every change writes an audit event in the same transaction.
"""

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from ..db import Tx
from ..state import Services
from . import audit, scopes, tokens
from .accounts import check_name
from .dashboard_auth import Actor, OrgAccess
from .errors import Conflict, Invalid, NotFound
from .ids import is_id, new_id

MAX_ACTIVE_TOKENS: Final = 50
MAX_SHOWN: Final = 100
DEFAULT_EXPIRY_DAYS: Final = 30
MAX_EXPIRY_DAYS: Final = 365
_HINT_CHARS: Final = 4


def token_view(row: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Never the secret: `hint` is the last few characters, enough to tell two tokens apart."""
    status = row["status"]
    if status == "active" and row["expires_at"] <= now:
        status = "expired"
    return {
        "id": row["_id"],
        "name": row["name"],
        "scopes": list(row["scopes"]),
        "hint": row["hint"],
        "status": status,
        "createdAt": row["created_at"],
        "expiresAt": row["expires_at"],
        "lastUsedAt": row.get("last_used_at"),
        "revokedAt": row.get("revoked_at"),
        "createdBy": row["user_id"],
    }


def expiry_days(value: object) -> int:
    """`expiresInDays`: a whole number from 1 to 365, or the default when it is left out."""
    if value is None:
        return DEFAULT_EXPIRY_DAYS
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_EXPIRY_DAYS:
        raise Invalid("invalid_expiry")
    return value


async def list_tokens(services: Services, access: OrgAccess) -> dict[str, Any]:
    """The org's most recent tokens, and the scopes a new one can be given."""
    rows = await (
        services.mongo.org(access.scope)
        .coll("api_tokens")
        .find({}, limit=MAX_SHOWN, sort=[("created_at", -1)])
    )
    now = services.clock.now()
    return {"tokens": [token_view(row, now) for row in rows], "scopes": scopes.catalog()}


async def create_token(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    name: object,
    granted: object,
    expires_in_days: object = None,
    *,
    source: Mapping[str, str] | None = None,
    within: Callable[[Tx, str, Mapping[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """
    The secret is in this one answer and nowhere else, ever.

    `source` says how the token came to be and is added to its audit event (a device login: `{"via":
    "device_login", "client": ...}`). `within(tx, secret, row)` runs more writes in the same transaction, so
    something that must exist exactly when the token does can be written with it (the device login marks its
    request approved, holding the secret sealed): it may run again if the transaction is retried.
    """
    title = check_name(name, max_len=80)
    chosen = scopes.check_scopes(granted)
    days = expiry_days(expires_in_days)
    now = services.clock.now()
    live = await (
        services.mongo.org(access.scope)
        .coll("api_tokens")
        .count({"status": "active", "expires_at": {"$gt": now}}, limit=MAX_ACTIVE_TOKENS)
    )
    if live >= MAX_ACTIVE_TOKENS:
        raise Conflict("token_limit")
    secret = tokens.new_token(tokens.API)
    row = {
        "_id": new_id("tok"),
        "user_id": actor.user_id,
        "name": title,
        "token_hash": tokens.hash_token(secret),
        "hint": secret[-_HINT_CHARS:],
        "scopes": chosen,
        "status": "active",
        "created_at": now,
        "expires_at": now + timedelta(days=days),
    }

    async def body(tx: Tx) -> None:
        await tx.org(access.scope).coll("api_tokens").insert_one(row)
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            action="token.created",
            at=now,
            target={"token_id": row["_id"]},
            meta={
                "name": title,
                "scopes": chosen,
                "expires_at": row["expires_at"],
                **(source or {}),
            },
        )
        if within is not None:
            await within(tx, secret, row)

    await services.mongo.transaction(body)
    return {**token_view(row, now), "token": secret}


async def revoke_token(
    services: Services, actor: Actor, access: OrgAccess, token_id: object
) -> dict[str, Any]:
    """Stops the token at once. Revoking one that is already revoked changes nothing and answers the same."""
    if not is_id(token_id):
        raise NotFound()
    now = services.clock.now()

    async def body(tx: Tx) -> dict[str, Any]:
        coll = tx.org(access.scope).coll("api_tokens")
        row = await coll.find_one({"_id": token_id})
        if row is None:
            raise NotFound()
        if row["status"] == "revoked":
            return row
        updated = await coll.find_one_and_update(
            {"_id": token_id},
            {"$set": {"status": "revoked", "revoked_at": now, "revoked_by": actor.user_id}},
        )
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            action="token.revoked",
            at=now,
            target={"token_id": token_id},
        )
        return updated or row

    return token_view(await services.mongo.transaction(body), now)
