"""
Sending one session to a tracker by hand. The automatic path (a delivery queued when the session ends) sends what the
summary wrote; this is for the person who wants to read that text first, change it, and choose where it goes.

`draft` is what the trackers would receive, and the places it can go. `create` queues ONE delivery to one of them with
the person's own title and body (`data`, which the worker uses in place of the draft's). It is an ordinary delivery in
every other way: tried again with backoff, listed in the delivery log, and counted in the session's `tickets` once it
has made its issue. Its `source` is unique, so it never collides with the automatic delivery to the same destination
(that one's key and event id are made without it) and a second send makes a second issue.
"""

import secrets
from typing import Any, Final

from ..db import Tx
from ..sessions import Session
from ..state import Services
from ..tenancy import audit
from ..tenancy.dashboard_auth import Actor, OrgAccess
from ..tenancy.errors import Conflict, Invalid, NotFound
from ..tenancy.ids import is_id
from ..tenancy.recordings import session_of
from ..tenancy.scope import ProjectScope
from . import connections
from .destinations import MAX_PER_PROJECT, view
from .queue import TRACKERS, new_delivery

MAX_TITLE: Final = 200
MAX_BODY: Final = 20_000
# `manage.tickets_of` lists at most this many issues for a session, so a session may not make more than that.
MAX_ISSUES: Final = MAX_PER_PROJECT


async def _session(services: Services, access: OrgAccess, session_id: object) -> Session:
    if not is_id(session_id):
        raise NotFound()
    row = await services.mongo.org(access.scope).coll("sessions").find_one({"_id": session_id})
    if row is None:
        raise NotFound()
    return session_of(row)


def _drafted(session: Session) -> dict[str, Any]:
    """The stored draft. Only an ended session has one, and for a moment after it ends it has none yet."""
    if session.status != "ended":
        raise Conflict("session_not_ended")
    if not session.ticket_draft:
        raise Conflict("summary_pending")
    return session.ticket_draft


async def _trackers(
    services: Services, access: OrgAccess, scope: ProjectScope
) -> list[dict[str, Any]]:
    """The project's Linear and GitHub destinations as the dashboard sees them: one whose connection was refused is `error`."""
    rows = (
        await services.mongo.project(scope)
        .coll("destinations")
        .find({"kind": {"$in": list(TRACKERS)}}, limit=MAX_PER_PROJECT, sort=[("created_at", 1)])
    )
    linked = await connections.summaries(
        services, access.scope, [r["connection_id"] for r in rows if r.get("connection_id")]
    )
    return [view(r, linked.get(str(r.get("connection_id")))) for r in rows]


def _name(destination: dict[str, Any]) -> str:
    """Where it goes, for a person to choose by: the repository, or the Linear team."""
    config = destination["config"]
    return str(
        config.get("repo")
        or config.get("team_name")
        or config.get("team_id")
        or destination["kind"]
    )


def _title(value: object) -> str:
    # One line, whatever was pasted.
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not 1 <= len(text) <= MAX_TITLE:
        raise Invalid(
            "invalid_issue_title",
            field="title",
            allowed={"minLength": 1, "maxLength": MAX_TITLE},
        )
    return text


def _body(value: object) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(text) <= MAX_BODY:
        raise Invalid(
            "invalid_issue_body", field="body", allowed={"minLength": 1, "maxLength": MAX_BODY}
        )
    return text


async def draft(services: Services, access: OrgAccess, session_id: object) -> dict[str, Any]:
    """What the trackers would receive for this session, and the project's active trackers it could go to."""
    session = await _session(services, access, session_id)
    saved = _drafted(session)
    scope = ProjectScope(access.scope.org_id, session.project_id)
    places = [d for d in await _trackers(services, access, scope) if d["status"] == "active"]
    return {
        "title": saved.get("title") or "",
        "body": saved.get("body_markdown") or "",
        "destinations": [{"id": d["id"], "kind": d["kind"], "name": _name(d)} for d in places],
    }


async def create(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    session_id: object,
    destination_id: object,
    title: object,
    body: object,
) -> dict[str, Any]:
    """Queue the session for one tracker with this title and body. The worker makes the issue."""
    issue_title, issue_body = _title(title), _body(body)
    session = await _session(services, access, session_id)
    # The worker fills in the rest (severity, links) from the draft, so it must exist.
    _drafted(session)
    scope = ProjectScope(access.scope.org_id, session.project_id)
    places = await _trackers(services, access, scope)
    chosen = next((d for d in places if d["id"] == destination_id), None)
    # Another project's, a webhook, gone, or not an id at all: all the same answer.
    if chosen is None:
        raise Invalid(
            "invalid_destination",
            field="destinationId",
            allowed=[d["id"] for d in places if d["status"] == "active"],
        )
    if chosen["status"] != "active":
        raise Conflict("destination_unavailable")

    now = services.clock.now()
    delivery = new_delivery(
        {"_id": chosen["id"], "kind": chosen["kind"]},
        session.id,
        "session.completed",
        now,
        {"title": issue_title, "body": issue_body},
        f"manual_{secrets.token_hex(6)}",
    )

    async def queue(tx: Tx) -> None:
        views = tx.project(scope)
        made = await views.coll("deliveries").count(
            {
                "session_id": session.id,
                "event": "session.completed",
                "kind": {"$in": list(TRACKERS)},
                "test": {"$ne": True},
            }
        )
        if made >= MAX_ISSUES:
            raise Conflict("issue_limit")
        await views.coll("deliveries").insert_one(delivery)
        # As a retry does: a session that is `created` stays so, the new issue is one more beside it.
        await views.coll("sessions").update_one(
            {"_id": session.id, "ticket_status": {"$in": ["failed", "skipped"]}},
            {"$set": {"ticket_status": "pending", "ticket_error": None}},
        )
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="session.sent_to_tracker",
            at=now,
            target={"session_id": session.id, "destination_id": chosen["id"]},
            meta={"kind": chosen["kind"]},
        )

    await services.mongo.transaction(queue)
    services.worker.wake()
    return {"deliveryId": delivery["_id"], "status": "pending"}
