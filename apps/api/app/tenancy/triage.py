"""
Triage: where a report stands (`triage`), who has it (`assignee_id`) and how urgent it is (`priority`).

A change and the audit events that record it are written in one transaction, one event per field that really
changed (setting what is already there writes nothing). The fields are optional on the row: a session from before
triage existed is `new`, unassigned and without a priority, so the filters read a missing field as that default
(`triage=new` matches a row with no `triage` at all) and nothing had to be backfilled.

Whoever may triage is decided by the route (`SessionsWrite`: a member or more, or a token holding `sessions:write`).
"""

import asyncio
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from ..db import Tx
from ..sessions import PRIORITIES, TRIAGE_STATES
from ..state import Services
from . import audit
from .dashboard_auth import Actor, OrgAccess
from .errors import Invalid, NotFound
from .ids import is_id
from .scope import ProjectScope

MAX_BULK: Final = 100
# "Open" is what still needs someone: every state but the two that close a report.
OPEN_STATES: Final = tuple(s for s in TRIAGE_STATES if s not in ("resolved", "ignored"))
TRIAGE_FILTERS: Final = (*TRIAGE_STATES, "open")
COUNT_CAP: Final = 1000

# The row field each audit event is about, and what the event is called.
_AUDIT: Final = {
    "triage": "session.triaged",
    "assignee_id": "session.assigned",
    "priority": "session.prioritized",
}
_PROJECTION: Final = {"project_id": 1, "triage": 1, "assignee_id": 1, "priority": 1}


def triage_filter(state: str) -> Any:
    """The `triage` condition of a list query. `new` and `open` also match a row that has no `triage` field."""
    if state == "new":
        return {"$in": [None, "new"]}
    if state == "open":
        return {"$in": [None, *OPEN_STATES]}
    return state


def check_changes(body: Mapping[str, Any], extra: frozenset[str] = frozenset()) -> dict[str, Any]:
    """The triage fields a request names, checked and under the row's own names. At least one is needed."""
    changes: dict[str, Any] = {}
    if "triage" in body:
        if body["triage"] not in TRIAGE_STATES:
            raise Invalid("invalid_triage", field="triage", allowed=list(TRIAGE_STATES))
        changes["triage"] = body["triage"]
    if "assigneeId" in body:
        if body["assigneeId"] is not None and not is_id(body["assigneeId"]):
            raise Invalid("invalid_assignee", field="assigneeId")
        changes["assignee_id"] = body["assigneeId"]
    if "priority" in body:
        if body["priority"] is not None and body["priority"] not in PRIORITIES:
            raise Invalid("invalid_priority", field="priority", allowed=list(PRIORITIES))
        changes["priority"] = body["priority"]
    if set(body) - {"triage", "assigneeId", "priority"} - extra or not changes:
        raise Invalid()
    return changes


async def _check_assignee(tx: Tx, access: OrgAccess, changes: Mapping[str, Any]) -> None:
    """Whoever is named must be a member of this organisation (not someone from another one)."""
    user_id = changes.get("assignee_id")
    if user_id is None:
        return
    member = await tx.org(access.scope).coll("memberships").find_one({"user_id": user_id})
    if member is None:
        raise Invalid("invalid_assignee", field="assigneeId")


def _before(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "triage": row.get("triage") or "new",
        "assignee_id": row.get("assignee_id"),
        "priority": row.get("priority"),
    }


async def _audit(
    tx: Tx,
    actor: Actor,
    access: OrgAccess,
    row: Mapping[str, Any],
    changes: Mapping[str, Any],
    now: datetime,
    *,
    bulk: bool,
) -> dict[str, Any]:
    """Record one event for each field of `row` that `changes` really changes; returns those fields."""
    before = _before(row)
    diff = {field: value for field, value in changes.items() if value != before[field]}
    scope = ProjectScope(access.scope.org_id, row["project_id"])
    for field, value in diff.items():
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action=_AUDIT[field],
            at=now,
            target={"session_id": row["_id"]},
            meta={"from": before[field], "to": value, **({"bulk": True} if bulk else {})},
        )
    return diff


async def update(
    services: Services, actor: Actor, access: OrgAccess, session_id: object, body: Mapping[str, Any]
) -> dict[str, Any]:
    changes = check_changes(body)
    if not is_id(session_id):
        raise NotFound()
    now = services.clock.now()

    async def run(tx: Tx) -> dict[str, Any]:
        sessions = tx.org(access.scope).coll("sessions")
        row = await sessions.find_one({"_id": session_id}, projection=_PROJECTION)
        if row is None:
            raise NotFound()
        await _check_assignee(tx, access, changes)
        if await _audit(tx, actor, access, row, changes, now, bulk=False):
            await sessions.update_one({"_id": session_id}, {"$set": changes})
        after = {**_before(row), **changes}
        return {
            "id": session_id,
            "triage": after["triage"],
            "assigneeId": after["assignee_id"],
            "priority": after["priority"],
        }

    return await services.mongo.transaction(run)


async def update_many(
    services: Services, actor: Actor, access: OrgAccess, body: Mapping[str, Any]
) -> dict[str, Any]:
    """The same change for up to 100 sessions. Ids that are not this organisation's are reported, not an error."""
    changes = check_changes(body, extra=frozenset({"ids"}))
    ids = body.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_BULK or not all(map(is_id, ids)):
        raise Invalid("invalid_ids", field="ids", allowed={"minItems": 1, "maxItems": MAX_BULK})
    wanted = list(dict.fromkeys(ids))
    now = services.clock.now()

    async def run(tx: Tx) -> dict[str, Any]:
        sessions = tx.org(access.scope).coll("sessions")
        rows = await sessions.find({"_id": {"$in": wanted}}, limit=MAX_BULK, projection=_PROJECTION)
        await _check_assignee(tx, access, changes)
        moved = [
            row["_id"]
            for row in rows
            if await _audit(tx, actor, access, row, changes, now, bulk=True)
        ]
        if moved:  # every row gets the same values, so one write covers them all
            await sessions.update_many({"_id": {"$in": moved}}, {"$set": changes})
        found = {row["_id"] for row in rows}
        return {
            "updated": len(moved),
            "unchanged": len(found) - len(moved),
            "missing": [i for i in wanted if i not in found],
        }

    return await services.mongo.transaction(run)


async def counts(
    services: Services, access: OrgAccess, actor: Actor, project_ids: list[str]
) -> dict[str, Any]:
    """What the list's tabs show: the new reports and the open ones assigned to the caller, each counted to 1,000."""
    sessions = services.mongo.org(access.scope).coll("sessions")
    scope = {"project_id": {"$in": project_ids}}
    new, mine = await asyncio.gather(
        sessions.count({**scope, "triage": triage_filter("new")}, limit=COUNT_CAP),
        sessions.count(
            {**scope, "assignee_id": actor.user_id, "triage": triage_filter("open")},
            limit=COUNT_CAP,
        ),
    )
    return {"new": new, "mine": mine, "capped": COUNT_CAP in (new, mine)}
