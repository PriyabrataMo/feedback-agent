"""
Who is calling the control-plane API, and what they may do in the org the URL names.

Two checks, in this order, on every control-plane request:

  authenticate   the bearer token is one we issued, has not expired, and belongs to an active user. It is a
                 signed-in user's dashboard token (`dbt_`) or an API token (`sbp_`) a user made for a machine.
  org_access     that user is a member of the org, with at least the role the action needs.

Only after both does an OrgScope exist. A user who is not a member gets the same 404 as an org that does
not exist, so org ids cannot be probed; a member whose role is too low gets 403.

An API token adds two narrowings, never a widening. It names one org (any other is the same 404), and a route
accepts it only when the token holds the scope the route declares (403 `insufficient_scope`); a route that
declares no scope is for signed-in users alone (403 `session_required`). The token acts for the user who made
it, so the user's role in the org *now* applies, capped at admin: a token never touches owners, and a user who
is demoted or removed takes their tokens' power with them.
"""

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from ..state import Services
from . import scopes, tokens
from .errors import Forbidden, NotFound, Unauthenticated
from .ids import is_id
from .scope import OrgScope

type Role = Literal["viewer", "member", "admin", "owner"]

ROLES: Final[tuple[Role, ...]] = ("viewer", "member", "admin", "owner")
_RANK: Final = {role: rank for rank, role in enumerate(ROLES)}

SESSION_LIFETIME: Final = timedelta(days=7)
# `last_used_at` is for the operator's eyes; writing it on every request would double the load.
_TOUCH_EVERY: Final = timedelta(minutes=10)
_TOKEN_TOUCH_EVERY: Final = timedelta(minutes=1)
# The most an API token can ever do in an org, whatever its creator's role.
API_TOKEN_ROLE_CAP: Final[Role] = "admin"


def rank(role: object) -> int:
    return _RANK.get(role, -1)  # type: ignore[call-overload]


@dataclass(frozen=True, slots=True)
class ApiTokenGrant:
    """What a verified API token is allowed: one org, and the scopes it was issued with."""

    id: str
    org_id: str
    scopes: frozenset[str]
    name: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class OrgRows:
    """The membership and org rows read next to authentication, so `org_access` need not wait for them."""

    org_id: str
    membership: dict[str, Any] | None
    org: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class Actor:
    user_id: str
    email: str
    name: str | None
    picture_url: str | None
    token_id: str  # the hash a dashboard token is stored under (what sign-out deletes), or an API token's id
    api_token: ApiTokenGrant | None = None
    rows: OrgRows | None = field(default=None, compare=False, repr=False)

    @property
    def via(self) -> dict[str, str] | None:
        """How an audit event says a token, not the person at a browser, made the change."""
        return {"type": "api_token", "id": self.api_token.id} if self.api_token else None


@dataclass(frozen=True, slots=True)
class OrgAccess:
    scope: OrgScope
    role: Role
    org: dict[str, Any]

    def can(self, role: Role) -> bool:
        return rank(self.role) >= rank(role)


def _bearer(authorization: str | None) -> str:
    scheme, _, value = (authorization or "").partition(" ")
    if scheme.lower() != "bearer":
        raise Unauthenticated()
    return value.strip()


async def _org_rows(services: Services, org_id: object, user_id: str) -> OrgRows | None:
    """The caller's membership and the org row, in one round trip. None when the URL names no org."""
    if not is_id(org_id):
        return None
    system = services.mongo.system("membership_check")
    membership, org = await asyncio.gather(
        system.coll("memberships").find_one({"org_id": org_id, "user_id": user_id}),
        system.coll("orgs").find_one({"_id": org_id}),
    )
    return OrgRows(org_id, membership, org)


async def authenticate(
    services: Services, authorization: str | None, org_id: object = None
) -> Actor:
    """
    Who is calling. Each lookup waits a network round trip, so the ones that do not depend on each other
    go together: once the token is known, the user, the membership in `org_id` (when the URL names an
    org) and the org row are read at the same time, not one after another.
    """
    value = _bearer(authorization)
    if tokens.well_formed(tokens.API, value):
        return await _authenticate_api_token(services, value, org_id)
    if not tokens.well_formed(tokens.DASHBOARD, value):
        raise Unauthenticated()
    token_id = tokens.hash_token(value)
    identity = services.mongo.identity()
    tokens_coll = identity.coll("auth_tokens")
    now = services.clock.now()
    row = await tokens_coll.find_one({"_id": token_id})
    if row is None or row["expires_at"] <= now:
        raise Unauthenticated()
    last_used = row.get("last_used_at")
    touch = last_used is None or now - last_used > _TOUCH_EVERY
    reads: list[Awaitable[Any]] = [
        identity.coll("users").find_one({"_id": row["user_id"]}),
        _org_rows(services, org_id, row["user_id"]),
    ]
    if touch:  # stamped alongside: a refused user's token still shows when it was last presented
        reads.append(tokens_coll.update_one({"_id": token_id}, {"$set": {"last_used_at": now}}))
    user, rows, *_ = await asyncio.gather(*reads)
    if user is None or user.get("status") != "active":
        raise Unauthenticated()
    return Actor(
        user["_id"], user["email"], user.get("name"), user.get("picture_url"), token_id, rows=rows
    )


async def _authenticate_api_token(services: Services, token: str, org_id: object = None) -> Actor:
    """Unknown, expired and revoked tokens are one answer, so the response says nothing about which."""
    digest = tokens.hash_token(token)
    now = services.clock.now()
    door = services.mongo.system("api_token_lookup").coll("api_tokens")
    row = await door.find_one({"token_hash": digest})
    if row is None or row["status"] != "active" or row["expires_at"] <= now:
        raise Unauthenticated()
    last_used = row.get("last_used_at")
    touch = last_used is None or now - last_used > _TOKEN_TOUCH_EVERY
    # A token names one org: any other is refused in `org_access` without a lookup.
    reads: list[Awaitable[Any]] = [
        services.mongo.identity().coll("users").find_one({"_id": row["user_id"]}),
        _org_rows(services, org_id if org_id == row["org_id"] else None, row["user_id"]),
    ]
    if touch:
        reads.append(door.update_one({"token_hash": digest}, {"$set": {"last_used_at": now}}))
    user, rows, *_ = await asyncio.gather(*reads)
    if user is None or user.get("status") != "active":
        raise Unauthenticated()
    grant = ApiTokenGrant(
        row["_id"], row["org_id"], frozenset(row["scopes"]), row["name"], row["expires_at"]
    )
    return Actor(
        user["_id"],
        user["email"],
        user.get("name"),
        user.get("picture_url"),
        row["_id"],
        grant,
        rows,
    )


async def org_access(
    services: Services,
    actor: Actor,
    org_id: object,
    at_least: Role = "viewer",
    scope: str | None = None,
) -> OrgAccess:
    """`scope` is what an API token must hold for this action; None means signed-in users only."""
    grant = actor.api_token
    if grant is not None:
        if scope is None:
            raise Forbidden("session_required")
        if org_id != grant.org_id:
            raise NotFound()
        if not scopes.allows(grant.scopes, scope):
            raise Forbidden(
                "insufficient_scope",
                required_scope=scope,
                message=f"This API token does not have the `{scope}` scope this endpoint needs. "
                "Make a token that has it under Settings, API tokens.",
            )
    if not is_id(org_id):
        raise NotFound()
    # `authenticate` read these when the URL named this org; otherwise read them together here.
    rows = actor.rows if actor.rows is not None and actor.rows.org_id == org_id else None
    rows = rows or await _org_rows(services, org_id, actor.user_id)
    if rows is None or rows.membership is None:
        raise NotFound()
    org = rows.org
    if org is None or org.get("status") == "deleting":
        raise NotFound()
    if org.get("status") != "active":
        raise Forbidden("org_suspended")
    membership = rows.membership
    role: Role = membership["role"]
    if grant is not None and rank(role) > rank(API_TOKEN_ROLE_CAP):
        role = API_TOKEN_ROLE_CAP
    if rank(role) < rank(at_least):
        raise Forbidden()
    return OrgAccess(OrgScope(org_id), role, org)
