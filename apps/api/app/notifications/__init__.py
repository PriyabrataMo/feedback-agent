"""
What Showbug tells people without being asked: an email when a report is ready (every report, or only high-severity
ones), when an integration stops delivering, and when someone is mentioned in a comment. Each member chooses per
organisation (`notification_prefs`, one row per member; absent a row the defaults apply).

Each event function writes its emails to the mail outbox (`email_jobs`, app/mail/jobs.py) and never raises: a
notification must not be able to break the report, the delivery or the comment that caused it. Each is safe to call
again for the same event: an email's `key` is unique, so a repeat adds nothing.
"""

import asyncio
import hashlib
import logging
from collections.abc import Mapping, Sequence
from typing import Any, Final

from ..mail.jobs import enqueue_notice, notice_job
from ..state import Services
from ..tenancy.dashboard_auth import Actor, OrgAccess, rank
from ..tenancy.errors import Invalid
from ..tenancy.orgs import MAX_MEMBERS
from ..tenancy.scope import OrgScope
from ..tickets import TicketDraft

log = logging.getLogger("showbug.notifications")

# API name -> stored field. Failing deliveries go to admins and owners only, whatever a viewer chose.
FIELDS: Final = {
    "newReport": "new_report",
    "highSeverity": "high_severity",
    "failingDeliveries": "failing_deliveries",
    "mentions": "mentions",
}
DEFAULTS: Final = {
    "newReport": False,
    "highSeverity": True,
    "failingDeliveries": True,
    "mentions": True,
}
HIGH: Final = ("high", "critical")


def _switches(row: Mapping[str, Any] | None) -> dict[str, bool]:
    row = row or {}
    return {name: bool(row.get(field, DEFAULTS[name])) for name, field in FIELDS.items()}


def _row_id(scope: OrgScope, user_id: str) -> str:
    """One row per member and org, so a repeated or concurrent save updates it instead of adding one."""
    digest = hashlib.sha256(f"{scope.org_id}\0{user_id}".encode()).hexdigest()
    return f"ntf_{digest[:32]}"


async def preferences(services: Services, access: OrgAccess, actor: Actor) -> dict[str, Any]:
    row = await (
        services.mongo.org(access.scope)
        .coll("notification_prefs")
        .find_one({"user_id": actor.user_id})
    )
    return {"preferences": _switches(row), "defaults": DEFAULTS, "email": actor.email}


async def update_preferences(
    services: Services, access: OrgAccess, actor: Actor, body: Mapping[str, Any]
) -> dict[str, Any]:
    if not body or set(body) - set(FIELDS) or not all(isinstance(v, bool) for v in body.values()):
        raise Invalid("invalid_preferences")
    fields = {FIELDS[name]: value for name, value in body.items()}
    await (
        services.mongo.org(access.scope)
        .coll("notification_prefs")
        .update_one(
            {"_id": _row_id(access.scope, actor.user_id), "user_id": actor.user_id},
            {"$set": {**fields, "updated_at": services.clock.now()}},
            upsert=True,
        )
    )
    return await preferences(services, access, actor)


# --- who hears about what -----------------------------------------------------------------------------


async def _recipients(
    services: Services,
    scope: OrgScope,
    wants: Any,
    *,
    only: Sequence[str] | None = None,
    min_role: str = "viewer",
) -> list[dict[str, Any]]:
    """The members (of `only`, if given) whose switches `wants` accepts, with their email addresses."""
    views = services.mongo.org(scope)
    members = await views.coll("memberships").find(
        {"user_id": {"$in": list(only)}} if only is not None else {},
        limit=MAX_MEMBERS,
        projection={"user_id": 1, "role": 1},
    )
    members = [m for m in members if rank(m["role"]) >= rank(min_role)]
    ids = [m["user_id"] for m in members]
    rows = await views.coll("notification_prefs").find({"user_id": {"$in": ids}}, limit=MAX_MEMBERS)
    chosen = {row["user_id"]: _switches(row) for row in rows}
    ids = [i for i in ids if wants(chosen.get(i, DEFAULTS))]
    users = services.mongo.identity().coll("users")
    found = await asyncio.gather(*(users.find_one({"_id": i}) for i in ids))
    return [u for u in found if u and u.get("email")]


async def _names(services: Services, scope: OrgScope, project_id: str | None) -> tuple[str, str]:
    views = services.mongo.org(scope)
    org = await views.coll("orgs").find_one({}, projection={"name": 1})
    project = (
        await views.coll("projects").find_one({"_id": project_id}, projection={"name": 1})
        if project_id
        else None
    )
    return (org or {}).get("name") or "Showbug", (project or {}).get("name") or "a project"


def _link(services: Services, path: str) -> str:
    return f"{services.settings.dashboard_base_url.rstrip('/')}/dashboard/{path}"


async def _send(
    services: Services,
    scope: OrgScope,
    kind: str,
    key: str,
    people: Sequence[Mapping[str, Any]],
    data: Mapping[str, Any],
) -> int:
    jobs = services.mongo.org(scope).coll("email_jobs")
    now = services.clock.now()
    queued = 0
    for person in people:
        job = notice_job(kind, f"{key}:{person['_id']}", person["email"], data, now)
        queued += await enqueue_notice(jobs, job, now)
    if queued:
        services.worker.wake()
    return queued


# --- the events ---------------------------------------------------------------------------------------


async def report_ready(services: Services, row: Mapping[str, Any], draft: TicketDraft) -> None:
    """A session was summarised: email the members who asked for new reports, or for high-severity ones."""
    try:
        scope = OrgScope.of_row(row)
        high = draft.severity in HIGH
        people = await _recipients(
            services, scope, lambda s: s["newReport"] or (high and s["highSeverity"])
        )
        if not people:
            return
        org, project = await _names(services, scope, row.get("project_id"))
        data = {
            "org": org,
            "project": project,
            "title": draft.title,
            "severity": draft.severity,
            "summary": draft.summary[:400],
            "page": ((row.get("env") or {}).get("page")) or draft.page_url[:200],
            "url": _link(services, f"{scope.org_id}/sessions/{row['_id']}"),
        }
        await _send(services, scope, "report", f"report:{row['_id']}", people, data)
    except Exception:
        log.exception("could not queue the report emails for %s", row.get("_id"))


async def delivery_failed(services: Services, doc: Mapping[str, Any], message: str) -> None:
    """A delivery ran out of tries (or had nowhere to go): email the admins who asked, once a day per destination."""
    try:
        if doc.get("test"):
            return
        scope = OrgScope.of_row(doc)
        people = await _recipients(
            services, scope, lambda s: s["failingDeliveries"], min_role="admin"
        )
        if not people:
            return
        org, project = await _names(services, scope, doc.get("project_id"))
        data = {
            "org": org,
            "project": project,
            "kind": doc.get("kind"),
            "error": message[:300],
            "url": _link(services, f"{scope.org_id}/projects/{doc['project_id']}/integrations"),
        }
        day = services.clock.now().strftime("%Y-%m-%d")
        await _send(
            services,
            scope,
            "delivery_failed",
            f"failed:{doc['destination_id']}:{day}",
            people,
            data,
        )
    except Exception:
        log.exception("could not queue the delivery-failed emails for %s", doc.get("_id"))


async def mention(
    services: Services,
    scope: OrgScope,
    *,
    session: Mapping[str, Any],
    comment: Mapping[str, Any],
    author: Actor,
    user_ids: Sequence[str],
) -> None:
    """A comment mentioned these members: email each who asked to hear about mentions (never the author)."""
    try:
        named = [u for u in user_ids if u != author.user_id]
        if not named:
            return
        people = await _recipients(services, scope, lambda s: s["mentions"], only=named)
        if not people:
            return
        org, project = await _names(services, scope, session.get("project_id"))
        at = comment.get("at_ms")
        data = {
            "org": org,
            "project": project,
            "author": author.name or author.email,
            "title": (session.get("ticket_draft") or {}).get("title"),
            "body": comment["body"][:300],
            "url": _link(services, f"{scope.org_id}/sessions/{session['_id']}")
            + (f"?t={at}" if at is not None else ""),
        }
        await _send(services, scope, "mention", f"mention:{comment['_id']}", people, data)
    except Exception:
        log.exception("could not queue the mention emails for %s", comment.get("_id"))
