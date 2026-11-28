"""
What the dashboard can do with a project's integrations. Owners and admins change them, viewers see them
and the delivery log. Every change is audit-logged in the same transaction. Secrets go in sealed and
never come back out: a view shows who a destination is connected as, nothing more.
"""

import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

import httpx

from .. import pagination
from ..db import Tx
from ..state import Services
from ..tenancy import audit
from ..tenancy.dashboard_auth import Actor, OrgAccess, org_access
from ..tenancy.errors import Conflict, Invalid, NotFound
from ..tenancy.ids import is_id, new_id
from ..tenancy.scope import OrgScope, ProjectScope, narrow
from ..tickets import TicketError
from ..tickets.sanitize import clean_line
from . import github, linear, webhook
from .destinations import MAX_PER_PROJECT, SECRETS, delivery_view, open_, seal, storable, view
from .queue import new_delivery
from .ssrf import Resolver, UnsafeUrl, check_url, system_resolver, vetted_address

STATE_TTL: Final = timedelta(minutes=10)
ROTATION_OVERLAP: Final = timedelta(hours=24)
_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def callback_url(services: Services, provider: str) -> str:
    return f"{services.settings.dashboard_base_url}/integrations/callback/{provider}"


def providers(services: Services) -> dict[str, Any]:
    s = services.settings
    return {
        "linear": {"oauth": bool(s.linear_client_id and s.linear_client_secret), "apiKey": True},
        "github": {
            "app": bool(
                s.github_app_id
                and s.github_app_private_key
                and s.github_app_slug
                and s.github_app_client_id
                and s.github_app_client_secret
            ),
            "pat": True,
        },
        "webhook": {"events": list(webhook.EVENTS)},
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
    return {"destinations": [view(r) for r in rows], "providers": providers(services)}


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
    services: Services, actor: Actor, scope: ProjectScope, row: dict[str, Any], how: str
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
            meta={"auth": how},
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


def _text(value: object, max_len: int, code: str = "invalid") -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise Invalid(code)
    return value.strip()


async def start_oauth(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, provider: str
) -> dict[str, str]:
    """A single-use state bound to this user, org and project; Linear also gets a PKCE verifier."""
    available = providers(services)
    if provider == "linear" and not available["linear"]["oauth"]:
        raise Invalid("linear_oauth_not_configured")
    if provider == "github" and not available["github"]["app"]:
        raise Invalid("github_app_not_configured")
    scope = await _scope(services, access, project_id)
    now = services.clock.now()
    state = secrets.token_urlsafe(32)
    state_id = hashlib.sha256(state.encode()).hexdigest()
    row: dict[str, Any] = {
        "_id": state_id,
        "user_id": actor.user_id,
        "provider": provider,
        "created_at": now,
        "expires_at": now + STATE_TTL,
    }
    s = services.settings
    if provider == "linear":
        verifier, challenge = linear.pkce_pair()
        row["verifier_enc"] = services.secrets.seal(verifier, context=f"oauth/{state_id}")
        url = linear.authorize_url(
            client_id=s.linear_client_id or "",
            redirect_uri=callback_url(services, "linear"),
            state=state,
            challenge=challenge,
        )
    else:
        url = github.install_url(s.github_app_slug or "", state)
    await services.mongo.project(scope).coll("oauth_states").insert_one(row)
    return {"url": url}


async def complete_oauth(
    services: Services, actor: Actor, body: Mapping[str, Any], http: httpx.AsyncClient
) -> dict[str, str]:
    """
    The provider sent the browser back to the dashboard, which forwards the query here with the
    user's session. The state must be unused, fresh, and started by this same user.
    """
    provider = body.get("provider")
    state = body.get("state")
    if provider not in ("linear", "github") or not isinstance(state, str) or len(state) > 200:
        raise Invalid("invalid_state")
    now = services.clock.now()
    state_id = hashlib.sha256(state.encode()).hexdigest()
    row = (
        await services.mongo.system("oauth_callback")
        .coll("oauth_states")
        .find_one_and_update({"_id": state_id, "used_at": None}, {"$set": {"used_at": now}})
    )
    if (
        row is None
        or row["expires_at"] <= now
        or row["user_id"] != actor.user_id
        or row["provider"] != provider
    ):
        raise Invalid("invalid_state")
    access = await org_access(services, actor, row["org_id"], "admin")
    scope = await _scope(services, access, row["project_id"])
    s = services.settings
    code = _text(body.get("code"), 512, "invalid_code")
    try:
        if provider == "linear":
            verifier = services.secrets.open(row["verifier_enc"], context=f"oauth/{state_id}")
            tokens = await linear.exchange_code(
                http,
                code=code,
                verifier=verifier,
                redirect_uri=callback_url(services, "linear"),
                client_id=s.linear_client_id or "",
                client_secret=s.linear_client_secret or "",
                now=now,
            )
            account = await linear.whoami(linear.api(http, tokens.access, oauth=True))
            dest = _base(scope, "linear", "oauth", actor, now)
            dest["account"] = account
            dest["secret_enc"] = seal(services.secrets, dest, "token", tokens.access)
            if tokens.refresh:
                dest["refresh_enc"] = seal(services.secrets, dest, "refresh", tokens.refresh)
            dest["token_expires_at"] = tokens.expires_at
        else:
            if body.get("setupAction") == "request":
                raise Invalid("github_install_pending")
            installation = _text(body.get("installationId"), 20, "invalid_installation")
            if not installation.isdigit():
                raise Invalid("invalid_installation")
            login = await github.verify_installation(
                http,
                code=code,
                installation_id=installation,
                client_id=s.github_app_client_id or "",
                client_secret=s.github_app_client_secret or "",
            )
            dest = _base(scope, "github", "app", actor, now)
            dest["account"] = {"id": installation, "name": login}
            dest["config"] = {"installation_id": installation}
    except TicketError as exc:
        raise Invalid("provider_refused" if exc.auth else "provider_unavailable") from None
    created = await _insert(services, actor, scope, dest, dest["auth"])
    return {"orgId": scope.org_id, "projectId": scope.project_id, "destinationId": created["_id"]}


async def connect_linear_key(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    body: Mapping[str, Any],
    http: httpx.AsyncClient,
) -> dict[str, Any]:
    key = _text(body.get("apiKey"), 200, "invalid_api_key")
    scope = await _scope(services, access, project_id)
    try:
        account = await linear.whoami(linear.api(http, key, oauth=False))
    except TicketError as exc:
        raise Invalid("provider_refused" if not exc.retryable else "provider_unavailable") from None
    dest = _base(scope, "linear", "api_key", actor, services.clock.now())
    dest["account"] = account
    dest["secret_enc"] = seal(services.secrets, dest, "token", key)
    return view(await _insert(services, actor, scope, dest, "api_key"))


async def connect_github_pat(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    body: Mapping[str, Any],
    http: httpx.AsyncClient,
) -> dict[str, Any]:
    token = _text(body.get("token"), 300, "invalid_token")
    scope = await _scope(services, access, project_id)
    try:
        login = await github.whoami(http, token)
    except TicketError as exc:
        raise Invalid("provider_refused" if not exc.retryable else "provider_unavailable") from None
    dest = _base(scope, "github", "pat", actor, services.clock.now())
    dest["account"] = {"name": login}
    dest["secret_enc"] = seal(services.secrets, dest, "token", token)
    return view(await _insert(services, actor, scope, dest, "pat"))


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
    created = await _insert(services, actor, scope, dest, "secret")
    return {"destination": view(created), "secret": secret}


async def _change(
    services: Services,
    actor: Actor,
    scope: ProjectScope,
    dest: dict[str, Any],
    update: dict[str, Any],
    action: str,
    meta: Mapping[str, Any] | None = None,
    then: Any = None,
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
    return view(row)


def _ids(value: object, max_items: int = 20) -> list[str]:
    if not isinstance(value, list) or len(value) > max_items:
        raise Invalid()
    return [_text(v, 100) for v in value]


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
    allowed = {
        "linear": {"teamId", "teamName", "labelIds", "linearProjectId", "status"},
        "github": {"repo", "repoId", "labels", "status"},
        "webhook": {"url", "events", "status"},
    }[kind]
    if not patch or set(patch) - allowed:
        raise Invalid()
    if kind == "linear":
        if "teamId" in patch:
            config["team_id"] = _text(patch["teamId"], 64)
            config["team_name"] = _text(patch.get("teamName") or patch["teamId"], 120)
            config.setdefault("label_ids", [])
        if "labelIds" in patch:
            config["label_ids"] = _ids(patch["labelIds"])
        if "linearProjectId" in patch:
            config["linear_project_id"] = (
                _text(patch["linearProjectId"], 64) if patch["linearProjectId"] else None
            )
        ready = bool(config.get("team_id"))
    elif kind == "github":
        if "repo" in patch:
            repo = _text(patch["repo"], 201)
            if not _REPO.fullmatch(repo):
                raise Invalid("invalid_repo")
            config["repo"] = repo
            repo_id = patch.get("repoId")
            config["repo_id"] = (
                str(repo_id) if isinstance(repo_id, (str, int)) and str(repo_id).isdigit() else None
            )
        if "labels" in patch:
            config["labels"] = _ids(patch["labels"], 10)
        ready = bool(config.get("repo"))
    else:
        if "url" in patch:
            config["url"] = await _check_hook_url(services, patch["url"], resolve)
        if "events" in patch:
            config["events"] = _events(patch["events"])
        ready = True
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
        {"$set": {"config": config, "status": status, "health.open_until": None}},
        "integration.updated",
        {"fields": sorted(patch)},
        resume,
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


async def options(
    services: Services,
    access: OrgAccess,
    project_id: object,
    destination_id: object,
    query: Mapping[str, str],
    http: httpx.AsyncClient,
) -> dict[str, Any]:
    """Live pickers: Linear teams, labels and projects; GitHub repositories and labels."""
    scope = await _scope(services, access, project_id)
    dest = await _dest(services, scope, destination_id, reveal=True)
    try:
        if dest["kind"] == "linear":
            token = open_(services.secrets, dest, "secret_enc", "token") or ""
            api = linear.api(http, token, oauth=dest["auth"] == "oauth")
            return await linear.options(
                api, query.get("team") or (dest["config"] or {}).get("team_id")
            )
        if dest["kind"] == "github":
            token, app = await _github_token(services, dest, http)
            out: dict[str, Any] = {
                "repos": await github.list_repos(http, token, app=app),
                "labels": [],
            }
            repo = query.get("repo") or (dest["config"] or {}).get("repo")
            if isinstance(repo, str) and _REPO.fullmatch(repo):
                out["labels"] = await github.list_labels(http, token, repo)
            return out
    except TicketError as exc:
        raise Invalid("provider_refused" if exc.auth else "provider_unavailable") from None
    raise Invalid()


async def _github_token(
    services: Services, dest: dict[str, Any], http: httpx.AsyncClient
) -> tuple[str, bool]:
    if dest["auth"] == "pat":
        return open_(services.secrets, dest, "secret_enc", "token") or "", False
    s = services.settings
    if not s.github_app_id or not s.github_app_private_key:
        raise Invalid("github_app_not_configured")
    tokens = github.AppTokens(http, s.github_app_id, s.github_app_private_key)
    return await tokens.token(str(dest["config"]["installation_id"])), True


async def test(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    destination_id: object,
    http: httpx.AsyncClient,
    resolve: Resolver = system_resolver,
) -> dict[str, Any]:
    """Webhook: a signed `ping` event. Linear and GitHub: check the credentials reach the target."""
    scope = await _scope(services, access, project_id)
    dest = await _dest(services, scope, destination_id, reveal=True)
    started = time.monotonic()
    code: int | None = None
    error: str | None = None
    try:
        if dest["kind"] == "webhook":
            event_id = new_id("evt")
            body = webhook.encode(
                event_id,
                "ping",
                services.clock.now().isoformat(),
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
        elif dest["kind"] == "linear":
            token = open_(services.secrets, dest, "secret_enc", "token") or ""
            await linear.whoami(linear.api(http, token, oauth=dest["auth"] == "oauth"))
        else:
            token, app = await _github_token(services, dest, http)
            repo = (dest["config"] or {}).get("repo")
            if repo:
                await github.list_labels(http, token, repo)
            else:
                await github.list_repos(http, token, app=app)
    except TicketError as exc:
        code, error = exc.status, exc.message
    latency = int((time.monotonic() - started) * 1000)
    now = services.clock.now()
    # In the delivery log, marked as a test, so "Send test event" can be seen to have happened.
    logged = new_delivery(dest, "test", "session.completed", now)
    logged |= {
        "key": f"{dest['_id']}:test:{logged['_id']}",  # the real key is one per session and event
        "status": "succeeded" if error is None else "dead",
        "attempts": 1,
        "max_attempts": 1,
        "done_at": now,
        "last_code": code,
        "last_latency_ms": latency,
        "last_error": clean_line(error, 300) if error else None,
        "test": True,
    }
    await services.mongo.project(scope).coll("deliveries").insert_one(logged)
    await audit.record(
        services.mongo,
        scope,
        actor_id=actor.user_id,
        via=actor.via,
        action="integration.tested",
        at=now,
        target={"destination_id": dest["_id"], "kind": dest["kind"]},
        meta={"ok": error is None, "code": code},
    )
    return {"ok": error is None, "code": code, "latencyMs": latency, "error": error}


async def remove(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    project_id: object,
    destination_id: object,
    http: httpx.AsyncClient,
) -> None:
    scope = await _scope(services, access, project_id)
    dest = await _dest(services, scope, destination_id, reveal=True)
    now = services.clock.now()

    async def body(tx: Tx) -> None:
        views = tx.project(scope)
        await views.coll("destinations").delete_one({"_id": dest["_id"]})
        await views.coll("deliveries").update_many(
            {"destination_id": dest["_id"], "status": {"$in": ["pending", "dead"]}},
            {"$set": {"status": "cancelled", "done_at": now, "updated_at": now}},
        )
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
    if dest["kind"] == "linear" and dest["auth"] == "oauth":
        token = open_(services.secrets, dest, "secret_enc", "token")
        if token:
            await linear.revoke(http, token)


async def retry_delivery(
    services: Services, actor: Actor, access: OrgAccess, project_id: object, delivery_id: object
) -> dict[str, Any]:
    scope = await _scope(services, access, project_id)
    if not is_id(delivery_id):
        raise NotFound()
    now = services.clock.now()

    async def body(tx: Tx) -> dict[str, Any] | None:
        row = (
            await tx.project(scope)
            .coll("deliveries")
            .find_one_and_update(
                {
                    "_id": delivery_id,
                    "status": {"$in": ["dead", "pending"]},
                    "test": {"$ne": True},
                },
                {
                    "$set": {
                        "status": "pending",
                        "attempts": 0,
                        "next_attempt_at": now,
                        "done_at": None,
                        "updated_at": now,
                    }
                },
            )
        )
        if row is not None:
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


async def retry_session(services: Services, access: OrgAccess, session: Any) -> None:
    """The session page's "retry ticket": every dead delivery of that session, due now."""
    scope = ProjectScope(access.scope.org_id, session.project_id)
    now = services.clock.now()
    views = services.mongo.project(scope)
    res = await views.coll("deliveries").update_many(
        {"session_id": session.id, "status": "dead", "test": {"$ne": True}},
        {"$set": {"status": "pending", "attempts": 0, "next_attempt_at": now, "done_at": None}},
    )
    if res.modified:
        await views.coll("sessions").update_one(
            {"_id": session.id, "ticket_status": "failed"},
            {"$set": {"ticket_status": "pending", "ticket_error": None}},
        )


# --- GitHub App events -----------------------------------------------------------------------------


def github_signature_ok(secret: str | None, body: bytes, header: str | None) -> bool:
    if not secret or not header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


async def github_event(services: Services, event: str | None, body: bytes) -> None:
    """An uninstalled or suspended App leaves its destinations in `error` until reconnected."""
    try:
        payload = json.loads(body)
    except ValueError:
        raise Invalid() from None
    if event != "installation" or not isinstance(payload, dict):
        return
    installation = str((payload.get("installation") or {}).get("id") or "")
    action = payload.get("action")
    if not installation.isdigit() or action not in ("deleted", "suspend", "unsuspend"):
        return
    now = services.clock.now()
    rows = services.mongo.system("github_app_webhook").coll("destinations")
    if action == "unsuspend":
        await rows.update_many(
            {
                "config.installation_id": installation,
                "status": "error",
                "config.repo": {"$exists": True},
            },
            {"$set": {"status": "active", "health.last_error": None, "updated_at": now}},
        )
        return
    message = (
        "The GitHub App was uninstalled" if action == "deleted" else "The GitHub App was suspended"
    )
    await rows.update_many(
        {"config.installation_id": installation},
        {"$set": {"status": "error", "health.last_error": message, "updated_at": now}},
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
        dest = _base(scope, "linear", "api_key", operator, now)
        labels = [x.strip() for x in env.get("LINEAR_LABEL_IDS", "").split(",") if x.strip()]
        dest |= {
            "status": "active",
            "account": {"name": "Linear (imported)"},
            "config": {
                "team_id": env["LINEAR_TEAM_ID"],
                "team_name": env["LINEAR_TEAM_ID"],
                "label_ids": labels,
            },
        }
        dest["secret_enc"] = seal(services.secrets, dest, "token", env["LINEAR_API_KEY"])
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
