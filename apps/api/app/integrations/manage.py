"""
What the dashboard can do with a project's destinations and its delivery log. Owners and admins change them,
viewers see them. A destination is a webhook (its signing secret sealed on the row) or the team or repository
a connection (app/integrations/connections.py) sends to. Every change is audit-logged in the same transaction.
"""

import time
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

import httpx

from .. import pagination
from ..db import DuplicateKey, Tx
from ..state import Services
from ..tenancy import audit
from ..tenancy.dashboard_auth import Actor, OrgAccess
from ..tenancy.errors import Conflict, Invalid, NotFound
from ..tenancy.ids import is_id, new_id
from ..tenancy.recordings import iso
from ..tenancy.scope import OrgScope, ProjectScope, narrow
from ..tickets import TicketError, TicketResult
from ..tickets.sanitize import clean_line
from . import connections, github, linear, slack, webhook
from .connections import required_text
from .destinations import MAX_PER_PROJECT, SECRETS, delivery_view, open_, seal, storable, view
from .queue import (
    TRACKERS,
    new_delivery,
    tickets_left_behind,
    tracker_tickets_waiting,
    wants,
)
from .ssrf import Resolver, UnsafeUrl, check_url, system_resolver, vetted_address

ROTATION_OVERLAP: Final = timedelta(hours=24)
# "Send test event" logs each try as a delivery marked `test`. A failed one is dead, which the done_at TTL never
# expires, and a test is never retried, so a destination keeps only its newest few.
TESTS_KEPT: Final = 10
# What each kind of tracker destination lets the admin choose.
TRACKER_FIELDS: Final = {
    "linear": {"teamId", "teamName", "labelIds", "linearProjectId"},
    "github": {"repo", "repoId", "labels"},
}


# --- reading -------------------------------------------------------------------------------------


async def _scope(services: Services, access: OrgAccess, project_id: object) -> ProjectScope:
    return await narrow(services.mongo, access.scope, project_id)


async def _dest(
    services: Services, scope: ProjectScope, destination_id: object, *, reveal: bool = False
) -> dict[str, Any]:
    if not is_id(destination_id):
        raise NotFound()
    row = (
        await services.mongo.project(scope)
        .coll("destinations")
        .find_one({"_id": destination_id}, reveal=SECRETS if reveal else ())
    )
    if row is None:
        raise NotFound()
    return row


async def overview(services: Services, access: OrgAccess, project_id: object) -> dict[str, Any]:
    scope = await _scope(services, access, project_id)
    rows = (
        await services.mongo.project(scope)
        .coll("destinations")
        .find({}, limit=MAX_PER_PROJECT, sort=[("created_at", 1)])
    )
    linked = await connections.summaries(
        services, access.scope, [r["connection_id"] for r in rows if r.get("connection_id")]
    )
    return {
        "destinations": [view(r, linked.get(str(r.get("connection_id")))) for r in rows],
        "providers": connections.providers(services),
    }


async def deliveries(
    services: Services,
    access: OrgAccess,
    project_id: object,
    query: Mapping[str, str],
    page: pagination.Page | None = None,
) -> dict[str, Any]:
    """The delivery log, newest first, a page at a time. `query` filters by status, destination, session."""
    scope = await _scope(services, access, project_id)
    page = page or pagination.Page(100)
    filter_: dict[str, Any] = {}
    if query.get("status") in ("pending", "running", "succeeded", "dead", "cancelled"):
        filter_["status"] = query["status"]
    if is_id(query.get("destination")):
        filter_["destination_id"] = query["destination"]
    if is_id(query.get("session")):
        filter_["session_id"] = query["session"]
    rows = (
        await services.mongo.project(scope)
        .coll("deliveries")
        .find(
            {**filter_, **pagination.after_filter("created_at", page)},
            limit=page.limit + 1,
            sort=[("created_at", -1), ("_id", -1)],
        )
    )
    rows, cursor = pagination.window(rows, page, "created_at")
    titles = await _titles(services, scope, [r["session_id"] for r in rows if not r.get("test")])
    return {
        "deliveries": [
            delivery_view(r) | {"sessionTitle": titles.get(r["session_id"])} for r in rows
        ],
        "nextCursor": cursor,
    }


async def _titles(services: Services, scope: ProjectScope, ids: list[str]) -> dict[str, str]:
    """What each session is called: the title its summary wrote, else the start of the summary."""
    unique = list(set(ids))
    if not unique:
        return {}
    rows = (
        await services.mongo.project(scope)
        .coll("sessions")
        .find(
            {"_id": {"$in": unique}},
            limit=len(unique),
            projection={"ticket_draft.title": 1, "summary": 1},
        )
    )
    named = {
        r["_id"]: (r.get("ticket_draft") or {}).get("title")
        or clean_line((r.get("summary") or "").split(". ")[0], 90)
        for r in rows
    }
    return {k: v for k, v in named.items() if v}


# --- writing -------------------------------------------------------------------------------------


async def _insert(
    services: Services,
    actor: Actor,
    scope: ProjectScope,
    row: dict[str, Any],
    meta: Mapping[str, Any],
) -> dict[str, Any]:
    async def body(tx: Tx) -> None:
        views = tx.project(scope)
        if await views.coll("destinations").count({}, limit=MAX_PER_PROJECT) >= MAX_PER_PROJECT:
            raise Conflict("too_many_destinations")
        await views.coll("destinations").insert_one(storable(row))
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="integration.connected",
            at=row["created_at"],
            target={"destination_id": row["_id"], "kind": row["kind"]},
            meta=meta,
        )

    await services.mongo.transaction(body)
    return await _dest(services, scope, row["_id"])


def _base(scope: ProjectScope, kind: str, auth: str, actor: Actor, now: datetime) -> dict[str, Any]:
    return {
        "_id": new_id("dst"),
        "org_id": scope.org_id,
        "project_id": scope.project_id,
        "kind": kind,
        "status": "setup",
        "auth": auth,
        "account": {},
        "config": {},
        "health": {"failures": 0},
        "created_by": actor.user_id,
        "created_at": now,
        "updated_at": now,
    }


async def _check_hook_url(services: Services, url: object, resolve: Resolver) -> str:
    production = services.settings.is_production
    try:
        checked = check_url(url, production=production)
        if production:
            parts = httpx.URL(checked)
            await vetted_address(
                parts.host, parts.port or 443, allow_private=False, resolve=resolve
            )
    except UnsafeUrl as exc:
        raise Invalid(f"webhook_{exc.reason}") from None
    return checked


def _events(value: object) -> list[str]:
    if not isinstance(value, list) or not value or any(e not in webhook.EVENTS for e in value):
        raise Invalid("invalid_events")
    return sorted(set(value))


async def create_webhook(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    body: Mapping[str, Any],
    resolve: Resolver = system_resolver,
) -> dict[str, Any]:
    """The signing secret is in this one answer and nowhere else, ever."""
    url = await _check_hook_url(services, body.get("url"), resolve)
    events = _events(body.get("events", list(webhook.EVENTS)))
    scope = await _scope(services, access, project_id)
    dest = _base(scope, "webhook", "secret", actor, services.clock.now())
    secret = webhook.new_secret()
    dest |= {"status": "active", "config": {"url": url, "events": events}}
    dest["account"] = {"name": httpx.URL(url).host}
    dest["secret_enc"] = seal(services.secrets, dest, "webhook", secret)
    created = await _insert(services, actor, scope, dest, {"auth": "secret"})
    return {"destination": view(created), "secret": secret}


async def create_slack(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """The incoming-webhook URL is the credential: it is sealed on the row and never read back."""
    url = slack.check_url(body.get("url"))
    minimum = slack.check_min_severity(body.get("minSeverity"))
    scope = await _scope(services, access, project_id)
    dest = _base(scope, "slack", "secret", actor, services.clock.now())
    dest |= {
        "status": "active",
        "config": {"events": list(slack.EVENTS), "min_severity": minimum},
        "account": {"name": "Slack"},
    }
    dest["secret_enc"] = seal(services.secrets, dest, "slack", url)
    created = await _insert(services, actor, scope, dest, {"auth": "secret"})
    return {"destination": view(created)}


async def _linked(services: Services, access: OrgAccess, row: dict[str, Any]) -> dict[str, Any]:
    """The destination as the dashboard sees it, with the connection it sends through."""
    found = await connections.summaries(
        services, access.scope, [row["connection_id"]] if row.get("connection_id") else []
    )
    return view(row, found.get(str(row.get("connection_id"))))


def _tracker_config(kind: str, patch: Mapping[str, Any], config: dict[str, Any]) -> bool:
    """Applies the choices in `patch` to `config`. True when there is a team or repository to send to."""
    if kind == "linear":
        if "teamId" in patch:
            config["team_id"] = required_text(patch["teamId"], 64)
            config["team_name"] = required_text(patch.get("teamName") or patch["teamId"], 120)
            config.setdefault("label_ids", [])
        if "labelIds" in patch:
            config["label_ids"] = _ids(patch["labelIds"])
        if "linearProjectId" in patch:
            config["linear_project_id"] = (
                required_text(patch["linearProjectId"], 64) if patch["linearProjectId"] else None
            )
        return bool(config.get("team_id"))
    if "repo" in patch:
        repo = required_text(patch["repo"], 201)
        if not github.REPO.fullmatch(repo):
            raise Invalid("invalid_repo")
        config["repo"] = repo
        repo_id = patch.get("repoId")
        config["repo_id"] = (
            str(repo_id) if isinstance(repo_id, (str, int)) and str(repo_id).isdigit() else None
        )
    if "labels" in patch:
        config["labels"] = _ids(patch["labels"], 10)
    return bool(config.get("repo"))


async def create_tracker(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """
    A Linear or GitHub destination that sends through one of the org's connections. With the team or
    repository chosen it is active at once, so no report arrives before it is ready.
    """
    kind = body.get("kind")
    if kind not in TRACKER_FIELDS:
        raise Invalid("invalid_kind")
    patch = {k: v for k, v in body.items() if k not in ("kind", "connectionId")}
    if set(patch) - TRACKER_FIELDS[kind]:
        raise Invalid()
    scope = await _scope(services, access, project_id)
    conn = await connections._row(services, access.scope, body.get("connectionId"))
    if conn["kind"] != kind:
        raise Invalid("connection_mismatch")
    if conn["status"] != "active":
        raise Invalid("connection_unavailable")
    dest = _base(scope, kind, conn["auth"], actor, services.clock.now())
    dest["connection_id"] = conn["_id"]
    ready = _tracker_config(kind, patch, dest["config"])
    dest["status"] = "active" if ready else "setup"
    created = await _insert(
        services, actor, scope, dest, {"auth": conn["auth"], "connection_id": conn["_id"]}
    )
    return await _linked(services, access, created)


async def _change(
    services: Services,
    actor: Actor,
    scope: ProjectScope,
    dest: dict[str, Any],
    update: dict[str, Any],
    action: str,
    meta: Mapping[str, Any] | None = None,
    then: Any = None,
    access: OrgAccess | None = None,
) -> dict[str, Any]:
    now = services.clock.now()

    async def body(tx: Tx) -> dict[str, Any] | None:
        row = (
            await tx.project(scope)
            .coll("destinations")
            .find_one_and_update(
                {"_id": dest["_id"]},
                {**update, "$set": {**update.get("$set", {}), "updated_at": now}},
            )
        )
        if then is not None:
            await then(tx, now)
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action=action,
            at=now,
            target={"destination_id": dest["_id"], "kind": dest["kind"]},
            meta=meta,
        )
        return row

    row = await services.mongo.transaction(body)
    if row is None:
        raise NotFound()
    return await _linked(services, access, row) if access else view(row)


def _ids(value: object, max_items: int = 20) -> list[str]:
    if not isinstance(value, list) or len(value) > max_items:
        raise Invalid()
    return [required_text(v, 100) for v in value]


async def update(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    destination_id: object,
    patch: Mapping[str, Any],
    resolve: Resolver = system_resolver,
) -> dict[str, Any]:
    scope = await _scope(services, access, project_id)
    dest = await _dest(services, scope, destination_id)
    config = dict(dest.get("config") or {})
    kind = dest["kind"]
    allowed = {**TRACKER_FIELDS, "webhook": {"url", "events"}, "slack": {"url", "minSeverity"}}
    if not patch or set(patch) - (allowed[kind] | {"status"}):
        raise Invalid()
    sealed: dict[str, Any] = {}
    moved: dict[str, Any] = {}
    if kind == "slack":
        if "url" in patch:
            sealed["secret_enc"] = seal(
                services.secrets, dest, "slack", slack.check_url(patch["url"])
            )
        if "minSeverity" in patch:
            config["min_severity"] = slack.check_min_severity(patch["minSeverity"])
        ready = True
    elif kind == "webhook":
        if "url" in patch:
            config["url"] = await _check_hook_url(services, patch["url"], resolve)
            # What the dashboard shows as "Connected as": the host it now sends to, as create_webhook sets it.
            moved["account"] = {"name": httpx.URL(config["url"]).host}
        if "events" in patch:
            config["events"] = _events(patch["events"])
        ready = True
    else:
        ready = _tracker_config(kind, patch, config) and bool(dest.get("connection_id"))
    status = dest["status"]
    if "status" in patch:
        if patch["status"] not in ("active", "paused"):
            raise Invalid("invalid_status")
        status = patch["status"]
    elif status == "setup" and ready:
        status = "active"
    if status == "active" and not ready:
        raise Invalid("setup_incomplete")

    async def resume(tx: Tx, now: datetime) -> None:
        if status == "active" and dest["status"] != "active":
            await (
                tx.project(scope)
                .coll("deliveries")
                .update_many(
                    {"destination_id": dest["_id"], "status": "pending"},
                    {"$set": {"next_attempt_at": now}},
                )
            )

    return await _change(
        services,
        actor,
        scope,
        dest,
        {
            "$set": {
                "config": config,
                "status": status,
                "health.open_until": None,
                **sealed,
                **moved,
            }
        },
        "integration.updated",
        {"fields": sorted(patch)},
        resume,
        access,
    )


async def rotate_secret(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, destination_id: object
) -> dict[str, Any]:
    """A new signing secret. The old one keeps signing (a second v1=) for 24 hours."""
    scope = await _scope(services, access, project_id)
    dest = await _dest(services, scope, destination_id, reveal=True)
    if dest["kind"] != "webhook":
        raise Invalid()
    old = open_(services.secrets, dest, "secret_enc", "webhook")
    secret = webhook.new_secret()
    now = services.clock.now()
    fields = {
        "secret_enc": seal(services.secrets, dest, "webhook", secret),
        "previous_secret_enc": seal(services.secrets, dest, "webhook_previous", old)
        if old
        else None,
        "previous_secret_until": now + ROTATION_OVERLAP,
    }
    row = await _change(
        services, actor, scope, dest, {"$set": fields}, "integration.secret_rotated"
    )
    return {"destination": row, "secret": secret}


async def test(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    destination_id: object,
    http: httpx.AsyncClient,
    resolve: Resolver = system_resolver,
) -> dict[str, Any]:
    """Webhook: a signed `ping` event. Linear and GitHub: the connection's credentials reach the target."""
    scope = await _scope(services, access, project_id)
    dest = await _dest(services, scope, destination_id, reveal=True)
    started = time.monotonic()
    code: int | None = None
    error: str | None = None
    try:
        if dest["kind"] == "slack":
            project = await _project_name(services, scope)
            url = open_(services.secrets, dest, "secret_enc", "slack") or ""
            code = await slack.post(http, url, slack.ping_message(project))
        elif dest["kind"] == "webhook":
            event_id = new_id("evt")
            body = webhook.encode(
                event_id,
                "ping",
                iso(services.clock.now()) or "",
                {"destination_id": dest["_id"], "message": "Test delivery from Showbug"},
            )
            code = await webhook.send(
                http,
                dest["config"]["url"],
                event_id=event_id,
                body=body,
                secrets_=[open_(services.secrets, dest, "secret_enc", "webhook") or ""],
                production=services.settings.is_production,
                resolve=resolve,
            )
        elif not dest.get("connection_id"):
            error = "this destination is not connected to an account"
        else:
            conn = await connections._row(
                services, access.scope, dest["connection_id"], reveal=True
            )
            result = await connections.probe(
                services, conn, http, (dest["config"] or {}).get("repo")
            )
            code, error = result["code"], result["error"]
    except TicketError as exc:
        code, error = exc.status, exc.message
    result = {
        "ok": error is None,
        "code": code,
        "latencyMs": int((time.monotonic() - started) * 1000),
        "error": error,
    }
    config = dest.get("config") or {}
    target = config.get("repo") if dest["kind"] == "github" else config.get("team_name")
    # In the delivery log, marked as a test, so "Send test event" can be seen to have happened; and on the
    # destination, so its card keeps saying how the last test went.
    now = await _log_test(services, actor, scope, dest, result)
    await (
        services.mongo.project(scope)
        .coll("destinations")
        .update_one(
            {"_id": dest["_id"]},
            {"$set": {"health.last_test": connections.last_test(result, now, target)}},
        )
    )
    return result


async def _log_test(
    services: Services,
    actor: Actor,
    scope: ProjectScope,
    dest: dict[str, Any],
    result: Mapping[str, Any],
    issue: bool = False,
) -> datetime:
    """
    A test in the delivery log (never retried, never a session's ticket), and in the audit log. `issue`: a
    "Send test issue", marked `test_kind` so the log can say so (the event names stay the validator's two).
    """
    now = services.clock.now()
    error = result["error"]
    logged = new_delivery(dest, "test", "session.completed", now)
    logged |= {
        "key": f"{dest['_id']}:test:{logged['_id']}",  # the real key is one per session and event
        "status": "succeeded" if error is None else "dead",
        "attempts": 1,
        "max_attempts": 1,
        "done_at": now,
        "last_code": result["code"],
        "last_latency_ms": result["latencyMs"],
        "last_error": clean_line(error, 300) if error else None,
        "external_id": result.get("externalId"),
        "external_url": result.get("url"),
        "test": True,
    }
    if issue:
        logged["test_kind"] = "issue"
    deliveries = services.mongo.project(scope).coll("deliveries")
    await deliveries.insert_one(logged)
    tests = {"destination_id": dest["_id"], "test": True}
    kept = await deliveries.find(
        tests,
        sort=[("created_at", -1), ("_id", -1)],
        limit=TESTS_KEPT,
        projection={"created_at": 1},
    )
    if len(kept) == TESTS_KEPT:
        # Only what is older than the oldest kept: a test logged meanwhile by another request stays.
        await deliveries.delete_many({**tests, "created_at": {"$lt": kept[-1]["created_at"]}})
    await audit.record(
        services.mongo,
        scope,
        actor_id=actor.user_id,
        via=actor.via,
        action="integration.test_issue" if issue else "integration.tested",
        at=now,
        target={"destination_id": dest["_id"], "kind": dest["kind"]},
        meta={"ok": error is None, "code": result["code"]},
    )
    return now


async def test_issue(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    destination_id: object,
    http: httpx.AsyncClient,
) -> dict[str, Any]:
    """
    "Send test issue": a real issue, titled "Showbug test issue", in the destination's repository or team with its
    labels, closed (GitHub) or archived (Linear) straight away. In the delivery log as a test, with its link.
    """
    scope = await _scope(services, access, project_id)
    dest = await _dest(services, scope, destination_id)
    if dest["kind"] not in TRACKERS:
        raise Invalid("not_a_tracker")
    if not dest.get("connection_id") or dest["status"] == "setup":
        raise Invalid("setup_incomplete")
    conn = await connections._row(services, access.scope, dest["connection_id"], reveal=True)
    config = dest.get("config") or {}
    started = time.monotonic()
    found: TicketResult | None = None
    close_error: str | None = None
    code: int | None = None
    error: str | None = None
    try:
        if dest["kind"] == "github":
            token, _app = await connections.github_token(services, conn, http)
            found, close_error = await github.test_issue(
                http, token, config["repo"], list(config.get("labels") or [])
            )
        else:
            oauth = conn["auth"] == "oauth"
            found, close_error = await connections.with_linear_token(
                services,
                conn,
                http,
                lambda token: linear.test_issue(http, token, oauth=oauth, config=config),
            )
    except TicketError as exc:
        code, error = exc.status, exc.message
    url = found.url if found and found.url and found.url.startswith("https://") else None
    result: dict[str, Any] = {
        "ok": error is None,
        "code": code,
        "latencyMs": int((time.monotonic() - started) * 1000),
        "error": error,
        "externalId": found.external_id if found else None,
        "url": url,
        "closed": found is not None and close_error is None,
        "closeError": clean_line(close_error, 300) if close_error else None,
    }
    await _log_test(services, actor, scope, dest, result, issue=True)
    return result


async def _project_name(services: Services, scope: ProjectScope) -> str:
    row = await (
        services.mongo.org(OrgScope(scope.org_id))
        .coll("projects")
        .find_one({"_id": scope.project_id}, projection={"name": 1})
    )
    return (row or {}).get("name") or ""


async def remove(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    destination_id: object,
) -> None:
    """Stops sending to this one place. The connection stays, for the org's other projects."""
    scope = await _scope(services, access, project_id)
    dest = await _dest(services, scope, destination_id)
    now = services.clock.now()

    async def body(tx: Tx) -> None:
        views = tx.project(scope)
        await views.coll("destinations").delete_one({"_id": dest["_id"]})
        waiting = await tracker_tickets_waiting(views, dest)
        await views.coll("deliveries").update_many(
            {"destination_id": dest["_id"], "status": {"$in": ["pending", "dead"]}},
            {"$set": {"status": "cancelled", "done_at": now, "updated_at": now}},
        )
        await tickets_left_behind(views, waiting)
        await audit.record(
            tx,
            scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="integration.removed",
            at=now,
            target={"destination_id": dest["_id"], "kind": dest["kind"]},
        )

    await services.mongo.transaction(body)


async def retry_delivery(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, delivery_id: object
) -> dict[str, Any]:
    scope = await _scope(services, access, project_id)
    if not is_id(delivery_id):
        raise NotFound()
    now = services.clock.now()

    async def body(tx: Tx) -> dict[str, Any] | None:
        coll = tx.project(scope).coll("deliveries")
        due = {"status": "pending", "next_attempt_at": now, "done_at": None, "updated_at": now}
        # A failed delivery gets its tries again; a waiting one only goes sooner.
        row = await coll.find_one_and_update(
            {"_id": delivery_id, "status": "dead", "test": {"$ne": True}},
            {"$set": {**due, "attempts": 0}},
        ) or await coll.find_one_and_update(
            {"_id": delivery_id, "status": "pending", "test": {"$ne": True}}, {"$set": due}
        )
        if row is not None:
            if row["kind"] in TRACKERS and row["event"] == "session.completed":
                await _ticket_on_its_way(tx.project(scope), row["session_id"])
            await audit.record(
                tx,
                scope,
                actor_id=actor.user_id,
                via=actor.via,
                action="delivery.retried",
                at=now,
                target={"delivery_id": row["_id"], "destination_id": row["destination_id"]},
            )
        return row

    row = await services.mongo.transaction(body)
    if row is None:
        raise NotFound()
    services.worker.wake()
    return delivery_view(row)


async def tickets_of(services: Services, access: OrgAccess, session: Any) -> list[dict[str, Any]]:
    """The issues this session made, one for each tracker that created one."""
    rows = await (
        services.mongo.project(ProjectScope(access.scope.org_id, session.project_id))
        .coll("deliveries")
        .find(
            {
                "session_id": session.id,
                "event": "session.completed",
                "kind": {"$in": list(TRACKERS)},
                "status": "succeeded",
            },
            limit=MAX_PER_PROJECT,
            sort=[("done_at", 1), ("_id", 1)],
        )
    )
    return [
        {"kind": r["kind"], "externalId": r.get("external_id"), "url": r.get("external_url")}
        for r in rows
    ]


async def tickets_on_the_way(services: Services, access: OrgAccess, session: Any) -> int:
    """
    How many trackers this session is still being sent to (queued, retrying or being sent). The session's ticket
    status turns `created` at the first issue, so the page keeps looking while this is not zero.
    """
    return await (
        services.mongo.project(ProjectScope(access.scope.org_id, session.project_id))
        .coll("deliveries")
        .count(
            {
                "session_id": session.id,
                "event": "session.completed",
                "kind": {"$in": list(TRACKERS)},
                "status": {"$in": ["pending", "running"]},
            },
            limit=MAX_PER_PROJECT,
        )
    )


async def retry_session(services: Services, access: OrgAccess, session: Any) -> int:
    """
    The session page's "send ticket": every dead delivery of the session is due again, and each active or paused
    destination that never got one (the session ended before it was connected) gets its first. How many were queued.
    """
    scope = ProjectScope(access.scope.org_id, session.project_id)
    now = services.clock.now()
    views = services.mongo.project(scope)
    rows = await views.coll("deliveries").find(
        {"session_id": session.id, "test": {"$ne": True}}, limit=100
    )
    dead = [r for r in rows if r["status"] == "dead"]
    reached = {r["destination_id"] for r in rows if r["event"] == "session.completed"}
    if dead:
        await views.coll("deliveries").update_many(
            {"_id": {"$in": [r["_id"] for r in dead]}, "status": "dead"},
            {"$set": {"status": "pending", "attempts": 0, "next_attempt_at": now, "done_at": None}},
        )
    # Waiting for a later try: due now, unless its destination is paused (that holds it on purpose).
    paused = {
        d["_id"]
        for d in await views.coll("destinations").find(
            {"status": "paused"}, limit=MAX_PER_PROJECT, projection={"_id": 1}
        )
    }
    waiting = [
        r
        for r in rows
        if r["status"] == "pending"
        and r["destination_id"] not in paused
        and r.get("next_attempt_at")
        and r["next_attempt_at"] > now
    ]
    if waiting:
        await views.coll("deliveries").update_many(
            {"_id": {"$in": [r["_id"] for r in waiting]}, "status": "pending"},
            {"$set": {"next_attempt_at": now, "updated_at": now}},
        )
    # A succeeded delivery row expires after 30 days, so "never sent" is checked against the session too. It keeps
    # only its newest issue's id; GitHub's is `owner/repo#n`, so a GitHub destination for that repository already
    # has its issue. (Linear needs no check: its issue id is derived from the session, so it cannot repeat.) An
    # older GitHub issue, when another tracker's landed after it, is not visible here.
    stored = await views.coll("sessions").find_one(
        {"_id": session.id}, projection={"ticket_external_id": 1}
    )
    newest = str((stored or {}).get("ticket_external_id") or "")
    first = [
        d
        for d in await views.coll("destinations").find(
            {"status": {"$in": ["active", "paused"]}}, limit=MAX_PER_PROJECT
        )
        if d["_id"] not in reached
        and wants(d, "session.completed")
        and not (
            d["kind"] == "github" and newest.startswith(f"{(d.get('config') or {}).get('repo')}#")
        )
    ]
    queued = len(dead) + len(waiting)
    for dest in first:
        try:
            await views.coll("deliveries").insert_one(
                new_delivery(dest, session.id, "session.completed", now)
            )
            queued += 1
        except DuplicateKey:  # a second click got there first
            pass
    if any(r["kind"] in TRACKERS for r in dead) or any(d["kind"] in TRACKERS for d in first):
        await _ticket_on_its_way(views, session.id)
    return queued


async def _ticket_on_its_way(views: Any, session_id: str) -> None:
    """
    A tracker delivery of the session is queued again (or for the first time), so a failed or skipped ticket is
    pending: the session page stops showing the old error and its retry button. A created one stays created.
    """
    await views.coll("sessions").update_one(
        {"_id": session_id, "ticket_status": {"$in": ["failed", "skipped"]}},
        {"$set": {"ticket_status": "pending", "ticket_error": None, "ticket_skip_reason": None}},
    )


# --- operator migration from the old env-wide tracker -----------------------------------------------


async def import_env(
    services: Services, org_id: str, project_id: str, env: Mapping[str, str]
) -> dict[str, Any]:
    """`python -m app.cli import-env-destination`: LINEAR_API_KEY/TEAM_ID or TICKET_WEBHOOK_* to a destination."""
    if (
        not await services.mongo.org(OrgScope(org_id))
        .coll("projects")
        .find_one({"_id": project_id})
    ):
        raise NotFound()
    scope = ProjectScope(org_id, project_id)
    now = services.clock.now()
    operator = Actor("operator", "", None, None, "")
    if env.get("LINEAR_API_KEY") and env.get("LINEAR_TEAM_ID"):
        conn = await connections.import_linear(
            services, OrgScope(org_id), env["LINEAR_API_KEY"], env["LINEAR_TEAM_ID"]
        )
        labels = [x.strip() for x in env.get("LINEAR_LABEL_IDS", "").split(",") if x.strip()]
        dest = _base(scope, "linear", "api_key", operator, now)
        dest |= {
            "status": "active",
            "connection_id": conn["_id"],
            "config": {
                "team_id": env["LINEAR_TEAM_ID"],
                "team_name": env["LINEAR_TEAM_ID"],
                "label_ids": labels,
            },
        }
    elif env.get("TICKET_WEBHOOK_URL") and env.get("TICKET_WEBHOOK_SECRET"):
        dest = _base(scope, "webhook", "secret", operator, now)
        dest |= {
            "status": "active",
            "account": {"name": httpx.URL(env["TICKET_WEBHOOK_URL"]).host},
            "config": {"url": env["TICKET_WEBHOOK_URL"], "events": list(webhook.EVENTS)},
        }
        dest["secret_enc"] = seal(services.secrets, dest, "webhook", env["TICKET_WEBHOOK_SECRET"])
    else:
        raise Invalid("nothing_to_import")
    dest.pop("created_by")
    await services.mongo.project(scope).coll("destinations").insert_one(storable(dest))
    return view(dest)
