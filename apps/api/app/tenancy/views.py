"""
Saved views: a name for a filter of the sessions list, kept by one person or shared with the whole organisation.

A view is only a filter (the list's own: app/routes/org_sessions.py, and the dashboard's lib/sessions-filter.ts), so
it holds no session data and opening one is the list with those filters. Who owns it decides what may be done. The
owner changes it, shares it or deletes it. An admin may also delete a shared view of someone else, or take it off
the shared list (it goes back to its owner); that is all. Someone else's personal view is a 404, as if it did not
exist. Every change writes an audit event in the same transaction.
"""

import asyncio
from collections.abc import Mapping
from typing import Any, Final, get_args

from ..db import ScopedCollection, Tx
from ..sessions import PRIORITIES, SessionStatus
from ..state import Services
from . import audit
from .accounts import check_name
from .dashboard_auth import Actor, OrgAccess
from .errors import Conflict, Forbidden, Invalid, NotFound
from .ids import is_id, new_id
from .triage import TRIAGE_FILTERS

MAX_PERSONAL: Final = 30  # for one person
MAX_SHARED: Final = 30  # for the whole organisation
MAX_LISTED: Final = 100
MAX_NAME: Final = 60
MAX_SEARCH: Final = 100  # the list's own limit on a search (routes/org_sessions.py)

# The keys of a filter, in the order a stored one is written. `range` is the "Created" choice, in days back.
FILTER_KEYS: Final = ("project", "status", "triage", "assignee", "priority", "range", "q", "order")
_CHOICES: Final[dict[str, tuple[str, ...]]] = {
    "status": get_args(SessionStatus),
    "triage": TRIAGE_FILTERS,
    "priority": (*PRIORITIES, "none"),
    "range": ("1", "7", "30"),
    "order": ("asc", "desc"),
}


def _bad() -> Invalid:
    return Invalid("invalid_view")


def check_filter(value: object) -> dict[str, Any]:
    """
    A sessions-list filter, cleaned: only the known keys, each with a value the list accepts. A null or blank
    value is left out, as is `order: desc` (newest first is the default and is not written down).
    """
    if not isinstance(value, Mapping) or any(key not in FILTER_KEYS for key in value):
        raise _bad()
    clean: dict[str, Any] = {}
    for key in FILTER_KEYS:
        raw = value.get(key)
        if raw is None:
            continue
        if key == "project":
            if not is_id(raw):
                raise _bad()
            clean[key] = raw
        elif key == "assignee":
            if not (is_id(raw) or raw in ("me", "none")):
                raise _bad()
            clean[key] = raw
        elif key == "q":
            if not isinstance(raw, str) or not raw.isprintable() or len(raw.strip()) > MAX_SEARCH:
                raise _bad()
            if text := raw.strip():
                clean[key] = text
        elif not isinstance(raw, str) or raw not in _CHOICES[key]:
            raise _bad()
        elif key != "order" or raw == "asc":
            clean[key] = raw
    return clean


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise _bad()
    return value


def _view(row: Mapping[str, Any], me: str, names: Mapping[str, str | None]) -> dict[str, Any]:
    return {
        "id": row["_id"],
        "name": row["name"],
        "shared": row["shared"],
        "filter": row["filter"],
        "ownerId": row["owner_id"],
        "ownerName": names.get(row["owner_id"]),
        "mine": row["owner_id"] == me,
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


async def _names(services: Services, actor: Actor, owner_ids: set[str]) -> dict[str, str | None]:
    """Who owns them: a name, else the email address; None for an account that is gone."""
    names: dict[str, str | None] = {actor.user_id: actor.name or actor.email}
    others = sorted(owner_ids - names.keys())
    users = services.mongo.identity().coll("users")
    found = await asyncio.gather(*(users.find_one({"_id": user_id}) for user_id in others))
    for user_id, user in zip(others, found, strict=True):
        names[user_id] = (user.get("name") or user["email"]) if user else None
    return names


def _seen_by(row: Mapping[str, Any] | None, me: str) -> Mapping[str, Any]:
    """The view if this person may know it exists: theirs, or shared. Anything else is the same 404."""
    if row is None or (row["owner_id"] != me and not row["shared"]):
        raise NotFound()
    return row


async def _room(views: ScopedCollection, me: str, shared: bool) -> None:
    """One more view must fit: a shared one among the organisation's, or a personal one among this person's."""
    if shared:
        full = await views.count({"shared": True}, limit=MAX_SHARED) >= MAX_SHARED
    else:
        mine = {"owner_id": me, "shared": False}
        full = await views.count(mine, limit=MAX_PERSONAL) >= MAX_PERSONAL
    if full:
        raise Conflict("view_limit")


async def list_views(services: Services, actor: Actor, access: OrgAccess) -> list[dict[str, Any]]:
    """The caller's own views and every shared one: theirs first, then by name."""
    rows = await (
        services.mongo.org(access.scope)
        .coll("saved_views")
        .find(
            {"$or": [{"owner_id": actor.user_id}, {"shared": True}]},
            limit=MAX_LISTED,
            sort=[("created_at", 1), ("_id", 1)],
        )
    )
    names = await _names(services, actor, {row["owner_id"] for row in rows})
    rows.sort(key=lambda r: (r["owner_id"] != actor.user_id, r["name"].casefold(), r["created_at"]))
    return [_view(row, actor.user_id, names) for row in rows]


async def create(
    services: Services, actor: Actor, access: OrgAccess, body: Mapping[str, Any]
) -> dict[str, Any]:
    if set(body) - {"name", "filter", "shared"}:
        raise _bad()
    title = check_name(body.get("name"), code="invalid_view_name", max_len=MAX_NAME)
    chosen = check_filter(body.get("filter"))
    share = _flag(body.get("shared", False))
    now = services.clock.now()
    row = {
        "_id": new_id("viw"),
        "owner_id": actor.user_id,
        "name": title,
        "shared": share,
        "filter": chosen,
        "created_at": now,
        "updated_at": now,
    }

    async def run(tx: Tx) -> None:
        views = tx.org(access.scope).coll("saved_views")
        await _room(views, actor.user_id, share)
        await views.insert_one(row)
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="view.created",
            at=now,
            target={"view_id": row["_id"]},
            meta={"name": title, "shared": share},
        )

    await services.mongo.transaction(run)
    return _view(row, actor.user_id, {actor.user_id: actor.name or actor.email})


async def update(
    services: Services, actor: Actor, access: OrgAccess, view_id: object, body: Mapping[str, Any]
) -> dict[str, Any]:
    """
    Send only what changes. The owner may change anything; an admin may only take someone else's shared view off
    the shared list (`shared: false`), and anyone else who can see it is refused.
    """
    if not is_id(view_id):
        raise NotFound()
    if not body or set(body) - {"name", "filter", "shared"}:
        raise _bad()
    changes: dict[str, Any] = {}
    if "name" in body:
        changes["name"] = check_name(body["name"], code="invalid_view_name", max_len=MAX_NAME)
    if "filter" in body:
        changes["filter"] = check_filter(body["filter"])
    if "shared" in body:
        changes["shared"] = _flag(body["shared"])
    now = services.clock.now()
    me = actor.user_id

    async def run(tx: Tx) -> dict[str, Any]:
        views = tx.org(access.scope).coll("saved_views")
        row = _seen_by(await views.find_one({"_id": view_id}), me)
        mine = row["owner_id"] == me
        if not mine and not (access.can("admin") and changes == {"shared": False}):
            raise Forbidden("view_owner_only")
        changed = {key: value for key, value in changes.items() if row[key] != value}
        if not changed:
            return dict(row)
        if mine and changed.get("shared") is not None:
            await _room(views, me, changed["shared"])
        await views.update_one({"_id": view_id}, {"$set": {**changed, "updated_at": now}})
        updated = {**row, **changed, "updated_at": now}
        await audit.record(
            tx,
            access.scope,
            actor_id=me,
            via=actor.via,
            action="view.updated",
            at=now,
            target={"view_id": view_id},
            meta={"name": updated["name"], "shared": updated["shared"], "changed": sorted(changed)},
        )
        return updated

    updated = await services.mongo.transaction(run)
    return _view(updated, me, await _names(services, actor, {updated["owner_id"]}))


async def delete(services: Services, actor: Actor, access: OrgAccess, view_id: object) -> None:
    """The owner's, or (for an admin) any shared view."""
    if not is_id(view_id):
        raise NotFound()
    now = services.clock.now()
    me = actor.user_id

    async def run(tx: Tx) -> None:
        views = tx.org(access.scope).coll("saved_views")
        row = _seen_by(await views.find_one({"_id": view_id}), me)
        if row["owner_id"] != me and not access.can("admin"):
            raise Forbidden("view_owner_only")
        if not await views.delete_one({"_id": view_id}):
            raise NotFound()  # another request deleted it first
        await audit.record(
            tx,
            access.scope,
            actor_id=me,
            via=actor.via,
            action="view.deleted",
            at=now,
            target={"view_id": view_id},
            meta={"name": row["name"], "shared": row["shared"]},
        )

    await services.mongo.transaction(run)
