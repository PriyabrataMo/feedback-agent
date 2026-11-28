"""
The org's audit trail: one row per change someone made through the dashboard. Append-only (the data
layer refuses updates and deletes), written in the same transaction as the change it records wherever
the change is transactional.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from ..db import Mongo, Tx
from .ids import new_id
from .scope import OrgScope, ProjectScope


async def record(
    views: Mongo | Tx,
    scope: OrgScope | ProjectScope,
    *,
    actor_id: str,
    action: str,
    at: datetime,
    target: Mapping[str, Any] | None = None,
    meta: Mapping[str, Any] | None = None,
) -> None:
    doc: dict[str, Any] = {
        "_id": new_id("aud"),
        "actor": {"type": "user", "id": actor_id},
        "action": action,
        "at": at,
    }
    if target:
        doc["target"] = dict(target)
    if meta:
        doc["meta"] = dict(meta)
    # A project's scope files the event under that project; the data layer adds the ids.
    if isinstance(scope, ProjectScope):
        await views.project(scope).coll("audit_events").insert_one(doc)
    else:
        await views.org(scope).coll("audit_events").insert_one(doc)


async def list_events(
    views: Mongo | Tx, scope: OrgScope, *, limit: int = 100
) -> list[dict[str, Any]]:
    rows = await views.org(scope).coll("audit_events").find({}, limit=limit, sort=[("at", -1)])
    return [
        {
            "id": row["_id"],
            "actor": row["actor"],
            "action": row["action"],
            "target": row.get("target"),
            "meta": row.get("meta"),
            "projectId": row.get("project_id"),
            "at": row["at"],
        }
        for row in rows
    ]
