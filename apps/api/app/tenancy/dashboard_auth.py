"""
Who is calling the dashboard API, and what they may do in the org the URL names.

Two checks, in this order, on every control-plane request:

  authenticate   the bearer token is one we issued, has not expired, and belongs to an active user.
  org_access     that user is a member of the org, with at least the role the action needs.

Only after both does an OrgScope exist. A user who is not a member gets the same 404 as an org that does
not exist, so org ids cannot be probed; a member whose role is too low gets 403.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final, Literal

from ..state import Services
from . import tokens
from .errors import Forbidden, NotFound, Unauthenticated
from .ids import is_id
from .scope import OrgScope

type Role = Literal["viewer", "member", "admin", "owner"]

ROLES: Final[tuple[Role, ...]] = ("viewer", "member", "admin", "owner")
_RANK: Final = {role: rank for rank, role in enumerate(ROLES)}

SESSION_LIFETIME: Final = timedelta(days=7)
# `last_used_at` is for the operator's eyes; writing it on every request would double the load.
_TOUCH_EVERY: Final = timedelta(minutes=10)


def rank(role: object) -> int:
    return _RANK.get(role, -1)  # type: ignore[call-overload]


@dataclass(frozen=True, slots=True)
class Actor:
    user_id: str
    email: str
    name: str | None
    picture_url: str | None
    token_id: str  # the hash the token is stored under; what sign-out deletes


@dataclass(frozen=True, slots=True)
class OrgAccess:
    scope: OrgScope
    role: Role
    org: dict[str, Any]

    def can(self, role: Role) -> bool:
        return rank(self.role) >= rank(role)


def _bearer(authorization: str | None) -> str:
    scheme, _, value = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not tokens.well_formed(tokens.DASHBOARD, value.strip()):
        raise Unauthenticated()
    return value.strip()


async def authenticate(services: Services, authorization: str | None) -> Actor:
    token_id = tokens.hash_token(_bearer(authorization))
    identity = services.mongo.identity()
    now = services.clock.now()
    row = await identity.coll("auth_tokens").find_one({"_id": token_id})
    if row is None or row["expires_at"] <= now:
        raise Unauthenticated()
    user = await identity.coll("users").find_one({"_id": row["user_id"]})
    if user is None or user.get("status") != "active":
        raise Unauthenticated()
    last_used = row.get("last_used_at")
    if last_used is None or now - last_used > _TOUCH_EVERY:
        await identity.coll("auth_tokens").update_one(
            {"_id": token_id}, {"$set": {"last_used_at": now}}
        )
    return Actor(user["_id"], user["email"], user.get("name"), user.get("picture_url"), token_id)


async def org_access(
    services: Services, actor: Actor, org_id: object, at_least: Role = "viewer"
) -> OrgAccess:
    if not is_id(org_id):
        raise NotFound()
    system = services.mongo.system("membership_check")
    membership = await system.coll("memberships").find_one(
        {"org_id": org_id, "user_id": actor.user_id}
    )
    if membership is None:
        raise NotFound()
    org = await system.coll("orgs").find_one({"_id": org_id})
    if org is None or org.get("status") == "deleting":
        raise NotFound()
    if org.get("status") != "active":
        raise Forbidden("org_suspended")
    role: Role = membership["role"]
    if rank(role) < rank(at_least):
        raise Forbidden()
    return OrgAccess(OrgScope(org_id), role, org)
