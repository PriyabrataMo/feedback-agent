"""
The org's audit trail: one row per change someone made through the dashboard or the API. Append-only (the
data layer refuses updates and deletes), written in the same transaction as the change it records wherever
the change is transactional.

`actor` is the person ("user"). When an API token made the change, `via` names the token, so "Dana, through the
CI token" is readable and revoking that token explains exactly which changes to look at. The few changes nobody
made at a browser say so: an `operator` (the CLI) or the `system` (the worker's retention job).
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal

from .. import pagination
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
    via: Mapping[str, str] | None = None,
    actor_type: Literal["user", "operator", "system"] = "user",
) -> None:
    doc: dict[str, Any] = {
        "_id": new_id("aud"),
        "actor": {"type": actor_type, "id": actor_id},
        "action": action,
        "at": at,
    }
    if via:
        doc["via"] = dict(via)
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
    views: Mongo | Tx, scope: OrgScope, *, page: pagination.Page
) -> tuple[list[dict[str, Any]], str | None]:
    """A page of events, newest first, and the cursor of the next page (None on the last)."""
    rows = await (
        views.org(scope)
        .coll("audit_events")
        .find(
            pagination.after_filter("at", page),
            limit=page.limit + 1,
            sort=[("at", -1), ("_id", -1)],
        )
    )
    rows, cursor = pagination.window(rows, page, "at")
    return [
        {
            "id": row["_id"],
            "actor": row["actor"],
            "via": row.get("via"),
            "action": row["action"],
            "target": row.get("target"),
            "meta": row.get("meta"),
            "projectId": row.get("project_id"),
            "at": row["at"],
        }
        for row in rows
    ], cursor
