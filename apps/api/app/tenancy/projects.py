"""
Projects and their SDK keys: what a customer embeds (docs/integration.md).

A project is one website or app. It owns the list of origins allowed to use its keys, its usage limits,
and one or more public keys (`pk_...`). A public key is not a secret: it ships in the customer's HTML,
and is only useful from an allowed origin. Revoking a key stops it at once; a project can hold several so
a key can be rotated without downtime.
"""

from collections.abc import Callable
from typing import Any, Final

from ..db import DuplicateKey, Tx
from ..state import Services
from . import audit, tokens
from .accounts import check_name
from .dashboard_auth import Actor, OrgAccess
from .errors import Conflict, Invalid, NotFound
from .ids import is_id, new_id, slugify, with_suffix
from .limits import MAX_ORIGIN_LENGTH, check_limits_patch, effective_limits
from .origins import check_allowed_origins, normalize_origin
from .scope import ProjectScope

MAX_PROJECTS: Final = 50
MAX_ACTIVE_KEYS: Final = 10
MAX_KEYS_SHOWN: Final = 100
_SLUG_ATTEMPTS: Final = 5
_STATUSES: Final = ("active", "suspended")
# What the origins endpoints take (`origin`): the same rule as an entry of `allowedOrigins`.
_ONE_ORIGIN: Final = {"format": "scheme://host[:port], no path", "maxLength": MAX_ORIGIN_LENGTH}


def project_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["_id"],
        "name": row["name"],
        "slug": row["slug"],
        "status": row["status"],
        "allowedOrigins": list(row.get("allowed_origins") or []),
        "reviewRequired": bool(row.get("review_required")),
        "limits": effective_limits(row.get("limits")).to_doc(),
        "createdAt": row["created_at"],
        "updatedAt": row.get("updated_at"),
    }


def key_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["_id"],
        "publicKey": row["public_key"],
        "label": row.get("label"),
        "status": row["status"],
        "createdAt": row["created_at"],
        "revokedAt": row.get("revoked_at"),
        "lastUsedAt": row.get("last_used_at"),
    }


def _key_doc(label: str | None, now: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "_id": new_id("key"),
        "public_key": tokens.new_public_key(),
        "status": "active",
        "created_at": now,
    }
    if label:
        doc["label"] = label
    return doc


def _label(value: object) -> str | None:
    if value in (None, ""):
        return None
    return check_name(value, code="invalid_label", max_len=80)


async def list_projects(services: Services, access: OrgAccess) -> list[dict[str, Any]]:
    rows = await (
        services.mongo.org(access.scope)
        .coll("projects")
        .find({"status": {"$in": list(_STATUSES)}}, limit=MAX_PROJECTS, sort=[("created_at", 1)])
    )
    return [project_view(row) for row in rows]


async def create_project(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    name: object,
    allowed_origins: object = None,
) -> dict[str, Any]:
    title = check_name(name)
    origins = check_allowed_origins([] if allowed_origins is None else allowed_origins)
    projects = services.mongo.org(access.scope).coll("projects")
    if await projects.count({"status": {"$in": list(_STATUSES)}}) >= MAX_PROJECTS:
        raise Conflict("project_limit")
    now = services.clock.now()
    project_id = new_id("prj")
    scope = ProjectScope(access.scope.org_id, project_id)  # a child of a scope already proven
    base = slugify(title, fallback="project")
    slug = base
    for _ in range(_SLUG_ATTEMPTS):
        row = {
            "_id": project_id,
            "name": title,
            "slug": slug,
            "status": "active",
            "allowed_origins": origins,
            "review_required": False,
            "created_at": now,
            "updated_at": now,
        }
        key = _key_doc("Default", now)

        async def body(tx: Tx, row: dict[str, Any] = row, key: dict[str, Any] = key) -> None:
            await tx.org(access.scope).coll("projects").insert_one(row)
            await tx.project(scope).coll("project_keys").insert_one(key)
            await audit.record(
                tx,
                scope,
                actor_id=actor.user_id,
                via=actor.via,
                action="project.created",
                at=now,
                meta={"name": title},
            )

        try:
            await services.mongo.transaction(body)
        except DuplicateKey as error:
            if error.collection != "projects":
                raise
            slug = with_suffix(base)
            continue
        return {**project_view(row), "keys": [key_view(key)]}
    raise Conflict("slug_taken")


async def _project(services: Services, access: OrgAccess, project_id: object) -> dict[str, Any]:
    if not is_id(project_id):
        raise NotFound()
    row = await services.mongo.org(access.scope).coll("projects").find_one({"_id": project_id})
    if row is None or row["status"] not in _STATUSES:
        raise NotFound()
    return row


async def live_row(services: Services, access: OrgAccess, project_id: object) -> dict[str, Any]:
    """
    The row of a project that is active or paused. A project that is being deleted is gone as far as its org can
    tell (app/tenancy/project_deletion.py), so it is NotFound, the same as one that never existed.
    """
    return await _project(services, access, project_id)


def _scope(access: OrgAccess, row: dict[str, Any]) -> ProjectScope:
    """The scope of a project row `_project` just read from this org: proven, so no second read."""
    return ProjectScope(access.scope.org_id, row["_id"])


async def get_project(services: Services, access: OrgAccess, project_id: object) -> dict[str, Any]:
    row = await _project(services, access, project_id)
    return {**project_view(row), "keys": await _keys(services, _scope(access, row))}


async def update_project(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, patch: object
) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise Invalid()
    row = await _project(services, access, project_id)
    scope = _scope(access, row)
    changes: dict[str, Any] = {}
    if "name" in patch:
        changes["name"] = check_name(patch["name"])
    if "allowedOrigins" in patch:
        changes["allowed_origins"] = check_allowed_origins(patch["allowedOrigins"])
    if "reviewRequired" in patch:
        if not isinstance(patch["reviewRequired"], bool):
            raise Invalid()
        changes["review_required"] = patch["reviewRequired"]
    if "status" in patch:
        if patch["status"] not in _STATUSES:
            raise Invalid("invalid_status", field="status", allowed=list(_STATUSES))
        changes["status"] = patch["status"]
    if "limits" in patch:
        for name, number in check_limits_patch(patch["limits"]).items():
            changes[f"limits.{name}"] = number
    unknown = set(patch) - {"name", "allowedOrigins", "reviewRequired", "status", "limits"}
    if unknown or not changes:
        raise Invalid()
    now = services.clock.now()

    async def body(tx: Tx) -> dict[str, Any] | None:
        updated = (
            await tx.org(access.scope)
            .coll("projects")
            .find_one_and_update({"_id": row["_id"]}, {"$set": {**changes, "updated_at": now}})
        )
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="project.updated",
            at=now,
            meta={"fields": sorted(patch)},
        )
        return updated

    updated = await services.mongo.transaction(body)
    if updated is None:
        raise NotFound()
    return {**project_view(updated), "keys": await _keys(services, scope)}


# --- allowed origins --------------------------------------------------------------------------------


async def list_origins(services: Services, access: OrgAccess, project_id: object) -> list[str]:
    row = await _project(services, access, project_id)
    return list(row.get("allowed_origins") or [])


async def _edit_origins(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    change: Callable[[list[str]], list[str]],
    meta: dict[str, str],
) -> list[str]:
    """
    Change the list inside one transaction, so two callers adding different origins at once both land:
    the second is re-run on top of the first. (`PATCH allowedOrigins` replaces the whole list instead.)
    `change` must be pure: the transaction may run it more than once.
    """
    scope = _scope(access, await _project(services, access, project_id))
    now = services.clock.now()

    async def body(tx: Tx) -> list[str]:
        projects = tx.org(access.scope).coll("projects")
        row = await projects.find_one({"_id": project_id})
        if row is None:
            raise NotFound()
        current = list(row.get("allowed_origins") or [])
        updated = change(current)
        if updated == current:
            return current
        await projects.update_one(
            {"_id": project_id}, {"$set": {"allowed_origins": updated, "updated_at": now}}
        )
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="project.updated",
            at=now,
            meta={"fields": ["allowedOrigins"], **meta},
        )
        return updated

    return await services.mongo.transaction(body)


async def add_origin(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, origin: object
) -> list[str]:
    """Adding an origin the project already has changes nothing."""
    normal = normalize_origin(origin)
    if normal is None:
        raise Invalid("invalid_origins", field="origin", allowed=_ONE_ORIGIN)
    return await _edit_origins(
        services,
        actor,
        access,
        project_id,
        lambda current: check_allowed_origins([*current, normal]),
        {"added": normal},
    )


async def remove_origin(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, origin: object
) -> list[str]:
    """Removing one the project does not have changes nothing. Pages on that origin stop being accepted."""
    normal = normalize_origin(origin)
    if normal is None:
        raise Invalid("invalid_origins", field="origin", allowed=_ONE_ORIGIN)
    return await _edit_origins(
        services,
        actor,
        access,
        project_id,
        lambda current: [item for item in current if item != normal],
        {"removed": normal},
    )


# --- keys -------------------------------------------------------------------------------------------


async def _keys(services: Services, scope: ProjectScope) -> list[dict[str, Any]]:
    rows = await (
        services.mongo.project(scope)
        .coll("project_keys")
        .find({}, limit=MAX_KEYS_SHOWN, sort=[("created_at", 1)])
    )
    return [key_view(row) for row in rows]


async def list_keys(
    services: Services, access: OrgAccess, project_id: object
) -> list[dict[str, Any]]:
    row = await _project(services, access, project_id)
    return await _keys(services, _scope(access, row))


async def create_key(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, label: object = None
) -> dict[str, Any]:
    scope = _scope(access, await _project(services, access, project_id))
    name = _label(label)
    keys = services.mongo.project(scope).coll("project_keys")
    if await keys.count({"status": "active"}) >= MAX_ACTIVE_KEYS:
        raise Conflict("key_limit")
    now = services.clock.now()
    key = _key_doc(name, now)

    async def body(tx: Tx) -> None:
        await tx.project(scope).coll("project_keys").insert_one(key)
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="key.created",
            at=now,
            target={"key_id": key["_id"]},
        )

    await services.mongo.transaction(body)
    return key_view(key)


async def revoke_key(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, key_id: object
) -> dict[str, Any]:
    scope = _scope(access, await _project(services, access, project_id))
    if not is_id(key_id):
        raise NotFound()
    now = services.clock.now()

    async def body(tx: Tx) -> dict[str, Any]:
        keys = tx.project(scope).coll("project_keys")
        row = await keys.find_one({"_id": key_id})
        if row is None:
            raise NotFound()
        if row["status"] == "revoked":
            return row
        updated = await keys.find_one_and_update(
            {"_id": key_id}, {"$set": {"status": "revoked", "revoked_at": now}}
        )
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="key.revoked",
            at=now,
            target={"key_id": key_id},
        )
        return updated or row

    return key_view(await services.mongo.transaction(body))
