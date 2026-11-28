"""
Sharing a session with someone outside the organisation: an expiring, revocable, read-only link.

The link holds a secret (`shl_` and 43 random characters, tokens.py), shown once when it is made. Only its SHA-256
is stored, so a leaked database cannot be replayed, and the hash is how the link is found: `resolve` is the one
place that opens the `share_lookup` door (db/system_access.py), a keyed read with no scope. It then builds the
session's own scope from the link's row, so everything after that goes through the same guarded views as the rest
of the application.

A link is good for one session and nothing else, until it expires (1 to 30 days) or someone revokes it. What it
opens is an allow-list (`shared_view`), never the whole session: no reporter, no usage, no tickets, no triage, no
internal ids. Anything wrong with a link, or with what it points at, is the same `NotFound`: a guesser learns
nothing and a person holding a dead link sees one answer however it died.

Making and revoking a link write an audit event in the same transaction. A link row outlives its expiry by 30 days
(the owner can still see who shared what), then the database drops it (`purge_at`, migration 0011).
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from ..db import Tx
from ..sessions import Session
from ..state import Services
from . import audit, tokens
from .dashboard_auth import Actor, OrgAccess
from .errors import Conflict, Invalid, NotFound
from .ids import is_id, new_id
from .recordings import session_of
from .scope import OrgScope, ProjectScope

DEFAULT_DAYS: Final = 7
MAX_DAYS: Final = 30
# Past this many live links a session is cluttered, not shared. Simultaneous requests may pass it by a few.
MAX_ACTIVE: Final = 10
MAX_LISTED: Final = 50
KEEP_AFTER_EXPIRY: Final = timedelta(days=30)

# What a shared view carries from the session (`Session.to_api()` names), and the parts of its page context that the
# player's console and network tabs read. Never `endUser`, `usage`, the ticket fields, triage, ids or the storage prefix.
_FIELDS: Final = (
    "title",
    "summary",
    "severity",
    "area",
    "frequency",
    "expected",
    "actual",
    "reproSteps",
    "url",
    "userAgent",
    "startedAt",
    "endedAt",
    "transcript",
)
_CONTEXT: Final = ("consoleLogs", "consoleErrors", "networkRequests", "failedRequests", "navigations")


def expiry_days(value: object) -> int:
    """`expiresInDays`: a whole number from 1 to 30, or a week when it is left out."""
    if value is None:
        return DEFAULT_DAYS
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_DAYS:
        raise Invalid(
            "invalid_expiry",
            field="expiresInDays",
            allowed={"min": 1, "max": MAX_DAYS},
            message="A share link expiry (expiresInDays) must be a whole number from 1 to 30.",
        )
    return value


def share_view(row: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """Never the secret: it is not stored, and the hash is not shown."""
    status = "revoked" if row.get("revoked_at") else "expired" if row["expires_at"] <= now else "active"
    return {
        "id": row["_id"],
        "createdBy": row["created_by"],
        "createdAt": row["created_at"],
        "expiresAt": row["expires_at"],
        "revokedAt": row.get("revoked_at"),
        "status": status,
    }


async def _session(services: Services, access: OrgAccess, session_id: object) -> Session:
    """The session in this organisation. Another organisation's is the same NotFound as one that does not exist."""
    if not is_id(session_id):
        raise NotFound()
    row = await services.mongo.org(access.scope).coll("sessions").find_one({"_id": session_id})
    if row is None:
        raise NotFound()
    return session_of(row)


async def create(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    session_id: object,
    expires_in_days: object = None,
) -> dict[str, Any]:
    """The secret is in this one answer and nowhere else, ever."""
    days = expiry_days(expires_in_days)
    session = await _session(services, access, session_id)
    if session.status != "ended":
        raise Conflict("session_not_ended")
    now = services.clock.now()
    scope = ProjectScope(access.scope.org_id, session.project_id)
    live = await (
        services.mongo.org(access.scope)
        .coll("share_links")
        .count(
            {"session_id": session.id, "revoked_at": None, "expires_at": {"$gt": now}},
            limit=MAX_ACTIVE,
        )
    )
    if live >= MAX_ACTIVE:
        raise Conflict("share_limit")
    secret = tokens.new_token(tokens.SHARE)
    expires = now + timedelta(days=days)
    row = {
        "_id": new_id("shr"),
        "session_id": session.id,
        "token_hash": tokens.hash_token(secret),
        "created_by": actor.user_id,
        "created_at": now,
        "expires_at": expires,
        "revoked_at": None,
        "revoked_by": None,
        "purge_at": expires + KEEP_AFTER_EXPIRY,
    }

    async def body(tx: Tx) -> None:
        await tx.project(scope).coll("share_links").insert_one(row)
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="session.shared",
            at=now,
            target={"session_id": session.id, "share_id": row["_id"]},
            meta={"expires_at": expires},
        )

    await services.mongo.transaction(body)
    return {**share_view(row, now), "token": secret}


async def list_for(services: Services, access: OrgAccess, session_id: object) -> list[dict[str, Any]]:
    """The session's links, newest first: live, expired and revoked, so the owner sees who shared what and until when."""
    session = await _session(services, access, session_id)
    rows = await (
        services.mongo.org(access.scope)
        .coll("share_links")
        .find(
            {"session_id": session.id},
            limit=MAX_LISTED,
            sort=[("created_at", -1), ("_id", -1)],
        )
    )
    now = services.clock.now()
    return [share_view(row, now) for row in rows]


async def revoke(
    services: Services, actor: Actor, access: OrgAccess, session_id: object, share_id: object
) -> None:
    """Stops the link at once. Revoking one that is already revoked changes nothing and says nothing more."""
    session = await _session(services, access, session_id)
    if not is_id(share_id):
        raise NotFound()
    now = services.clock.now()
    scope = ProjectScope(access.scope.org_id, session.project_id)

    async def body(tx: Tx) -> None:
        links = tx.project(scope).coll("share_links")
        row = await links.find_one({"_id": share_id, "session_id": session.id})
        if row is None:
            raise NotFound()
        if row.get("revoked_at") is not None:
            return
        await links.update_one(
            {"_id": share_id, "revoked_at": None},
            {"$set": {"revoked_at": now, "revoked_by": actor.user_id}},
        )
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="session.share_revoked",
            at=now,
            target={"session_id": session.id, "share_id": share_id},
        )

    await services.mongo.transaction(body)


# --- what a link opens ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Shared:
    """A live link and what it points at: the session, the names the page shows, and the link's own row."""

    session: Session
    org_name: str
    project_name: str
    expires_at: datetime


async def resolve(services: Services, token: str) -> Shared:
    """
    The session a link opens, or NotFound for any reason at all: a secret that is malformed or unknown, a link that
    is revoked or expired, an organisation that is suspended or being deleted, a project being deleted, a session
    that is gone. The shape is checked before anything is read, so garbage never reaches the database.
    """
    if not tokens.well_formed(tokens.SHARE, token):
        raise NotFound()
    link = (
        await services.mongo.system("share_lookup")
        .coll("share_links")
        .find_one({"token_hash": tokens.hash_token(token)})
    )
    if link is None or link.get("revoked_at") is not None or link["expires_at"] <= services.clock.now():
        raise NotFound()
    # From here the link's row names the tenant, and the reads are the ordinary guarded ones.
    org_scope, scope = OrgScope.of_row(link), ProjectScope.of_row(link)
    org_views = services.mongo.org(org_scope)
    org, project, row = await asyncio.gather(
        org_views.coll("orgs").find_one({}, projection={"name": 1, "status": 1}),
        org_views.coll("projects").find_one(
            {"_id": scope.project_id}, projection={"name": 1, "status": 1}
        ),
        services.mongo.project(scope).coll("sessions").find_one({"_id": link["session_id"]}),
    )
    if (
        org is None
        or org.get("status") != "active"
        or project is None
        or project.get("status") == "deleting"
        or row is None
    ):
        raise NotFound()
    return Shared(session_of(row), org["name"], project["name"], link["expires_at"])


def shared_view(shared: Shared, detail: Mapping[str, Any]) -> dict[str, Any]:
    """
    What the public page gets: the allow-list above, out of `detail` (the session as the dashboard reads it, with
    its stored media and replay counts), the two names, and when the link ends. Nothing else is ever copied across.
    """
    context = detail.get("context") or {}
    return {
        **{name: detail.get(name) for name in _FIELDS},
        "context": {name: context[name] for name in _CONTEXT if name in context},
        "hasVideo": detail["mediaChunks"] > 0,
        "replaySegments": detail["replaySegments"],
        "projectName": shared.project_name,
        "orgName": shared.org_name,
        "expiresAt": shared.expires_at,
    }
