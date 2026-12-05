"""
An organisation's connections to Linear and GitHub. A workspace or an installation is connected once (an OAuth
grant, a GitHub App installation, an API key or a token) and holds the sealed credentials; every project's
destination of that kind refers to it and chooses only the team or repository and labels. Disconnecting removes
the connection and the destinations that sent through it, so nothing keeps using the credentials.

Owners and admins change connections; viewers see them. Every change writes an audit event in the same
transaction. Secrets go in sealed and never come back out: a view shows who a connection is connected as.
"""

import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

import httpx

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
from .destinations import open_, seal
from .queue import tickets_left_behind, tracker_tickets_waiting

STATE_TTL: Final = timedelta(minutes=10)
# A Linear OAuth access token this close to its expiry is refreshed before it is used.
REFRESH_EARLY: Final = timedelta(minutes=2)
MAX_PER_ORG: Final = 20  # what an org may connect
# What a list reads: migration 0007 can leave an org with more than the cap, and every one must show.
MAX_LISTED: Final = 200
KINDS: Final = ("linear", "github")
# A connection's secrets (not a destination's webhook secret).
CONNECTION_SECRETS: Final = ("secret_enc", "refresh_enc")


def required_text(value: object, max_len: int, code: str = "invalid") -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise Invalid(code)
    return value.strip()


# A pasted key or token goes into an HTTP header as is. A header holds ASCII only (httpx raises on anything else),
# and no key or token Linear or GitHub issues has a space or a control character inside.
_CREDENTIAL: Final = re.compile(r"[!-~]+")


def credential_text(value: object, max_len: int, code: str) -> str:
    """A pasted API key or token, trimmed: printable ASCII with nothing blank inside, or Invalid(code)."""
    text = required_text(value, max_len, code)
    if not _CREDENTIAL.fullmatch(text):
        raise Invalid(code)
    return text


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


def view(row: dict[str, Any], used_by: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """Never a secret: `account` is who it is connected as."""
    health = row.get("health") or {}
    out: dict[str, Any] = {
        "id": row["_id"],
        "kind": row["kind"],
        "auth": row["auth"],
        "status": row["status"],
        "account": row.get("account") or {},
        "health": {
            "lastError": health.get("last_error"),
            "lastErrorAt": health.get("last_error_at"),
            "lastOkAt": health.get("last_ok_at"),
            "lastTest": health.get("last_test"),
        },
        "createdAt": row["created_at"],
        "updatedAt": row.get("updated_at"),
    }
    if used_by is not None:
        out["usedBy"] = used_by
    return out


# --- reading ---------------------------------------------------------------------------------------


async def _row(
    services: Services, scope: OrgScope, connection_id: object, *, reveal: bool = False
) -> dict[str, Any]:
    if not is_id(connection_id):
        raise NotFound()
    row = (
        await services.mongo.org(scope)
        .coll("connections")
        .find_one({"_id": connection_id}, reveal=CONNECTION_SECRETS if reveal else ())
    )
    if row is None:
        raise NotFound()
    return row


async def overview(services: Services, access: OrgAccess) -> dict[str, Any]:
    """The org's connections, each with the projects whose destinations send through it."""
    org = services.mongo.org(access.scope)
    rows = await org.coll("connections").find({}, limit=MAX_LISTED, sort=[("created_at", 1)])
    used: dict[str, list[dict[str, str]]] = {r["_id"]: [] for r in rows}
    if rows:
        dests = await org.coll("destinations").find(
            {"connection_id": {"$in": list(used)}},
            limit=1000,
            projection={"project_id": 1, "connection_id": 1},
        )
        names: dict[str, str] = {
            p["_id"]: str(p.get("name") or p["_id"])
            for p in await org.coll("projects").find(
                {"_id": {"$in": sorted({d["project_id"] for d in dests})}},
                limit=1000,
                projection={"name": 1},
            )
        }
        for d in dests:
            used[d["connection_id"]].append(
                {
                    "projectId": d["project_id"],
                    "projectName": names.get(d["project_id"]) or d["project_id"],
                    "destinationId": d["_id"],
                }
            )
    return {
        "connections": [view(r, used[r["_id"]]) for r in rows],
        "providers": providers(services),
    }


async def summaries(
    services: Services, scope: OrgScope, ids: list[str]
) -> dict[str, dict[str, Any]]:
    """What a destination shows about the connection it sends through."""
    if not ids:
        return {}
    rows = (
        await services.mongo.org(scope)
        .coll("connections")
        .find({"_id": {"$in": sorted(set(ids))}}, limit=MAX_LISTED)
    )
    return {r["_id"]: view(r) for r in rows}


# --- connecting ------------------------------------------------------------------------------------


def _new(scope: OrgScope, kind: str, auth: str, actor: Actor, now: datetime) -> dict[str, Any]:
    return {
        "_id": new_id("con"),
        "org_id": scope.org_id,
        "kind": kind,
        "auth": auth,
        "status": "active",
        "account": {},
        "config": {},
        "health": {},
        "created_by": actor.user_id,
        "created_at": now,
        "updated_at": now,
    }


async def _same_account(services: Services, scope: OrgScope, row: Mapping[str, Any]) -> str | None:
    """
    The org's connection to this very account, if it has one: an OAuth grant or an App installation names the
    account, so connecting it again renews that connection (and its destinations carry on) instead of adding one.
    """
    account_id = row["account"].get("id")
    if not account_id:
        return None
    found = (
        await services.mongo.org(scope)
        .coll("connections")
        .find_one(
            {"kind": row["kind"], "auth": row["auth"], "account.id": account_id},
            projection={"_id": 1},
        )
    )
    return str(found["_id"]) if found else None


async def _save(
    services: Services, actor: Actor, access: OrgAccess, row: dict[str, Any], *, renew: bool = False
) -> dict[str, Any]:
    """Stores a new connection, or with `renew` (its id is the existing one's, and its secrets are sealed to it) replaces one's credentials."""
    scope = access.scope
    now = row["updated_at"]

    async def body(tx: Tx) -> None:
        views = tx.org(scope).coll("connections")
        if renew:
            fields = ("account", "config", "secret_enc", "refresh_enc", "token_expires_at")
            res = await views.update_one(
                {"_id": row["_id"]},
                {
                    "$set": {
                        **{k: row[k] for k in fields if k in row},
                        "status": "active",
                        "updated_at": now,
                    },
                    "$unset": {k: "" for k in fields if k not in row}
                    | {"health.last_error": "", "health.last_error_at": ""},
                },
            )
            if res.matched == 0:
                raise Conflict("connection_changed")
            await _audit(tx, scope, actor, "connection.renewed", row["_id"], row, now)
            return
        if await views.count({}, limit=MAX_PER_ORG) >= MAX_PER_ORG:
            raise Conflict("too_many_connections")
        await views.insert_one({k: v for k, v in row.items() if k != "org_id"})
        await _audit(tx, scope, actor, "connection.created", row["_id"], row, now)

    await services.mongo.transaction(body)
    return await _row(services, scope, row["_id"])


async def _audit(
    tx: Tx,
    scope: OrgScope,
    actor: Actor,
    action: str,
    connection_id: str,
    row: Mapping[str, Any],
    now: datetime,
    meta: Mapping[str, Any] | None = None,
) -> None:
    await audit.record(
        tx,
        scope,
        actor_id=actor.user_id,
        via=actor.via,
        action=action,
        at=now,
        target={"connection_id": connection_id, "kind": row["kind"]},
        meta={"auth": row["auth"], **(meta or {})},
    )


async def connect_linear_key(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    body: Mapping[str, Any],
    http: httpx.AsyncClient,
) -> dict[str, Any]:
    key = credential_text(body.get("apiKey"), 200, "invalid_api_key")
    try:
        account = await linear.whoami(linear.api(http, key, oauth=False))
    except TicketError as exc:
        raise Invalid("provider_refused" if not exc.retryable else "provider_unavailable") from None
    row = _new(access.scope, "linear", "api_key", actor, services.clock.now())
    row["account"] = account
    row["secret_enc"] = seal(services.secrets, row, "token", key)
    return view(await _save(services, actor, access, row))


async def connect_github_pat(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    body: Mapping[str, Any],
    http: httpx.AsyncClient,
) -> dict[str, Any]:
    token = credential_text(body.get("token"), 300, "invalid_token")
    try:
        login = await github.whoami(http, token)
    except TicketError as exc:
        raise Invalid("provider_refused" if not exc.retryable else "provider_unavailable") from None
    row = _new(access.scope, "github", "pat", actor, services.clock.now())
    row["account"] = {"name": login}
    row["secret_enc"] = seal(services.secrets, row, "token", token)
    return view(await _save(services, actor, access, row))


async def start_oauth(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    provider: str,
    project_id: object = None,
) -> dict[str, str]:
    """
    A single-use state bound to this user and org (and the project the person started from, which the
    callback returns to). Linear also gets a PKCE verifier.
    """
    available = providers(services)
    if provider == "linear" and not available["linear"]["oauth"]:
        raise Invalid("linear_oauth_not_configured")
    if provider == "github" and not available["github"]["app"]:
        raise Invalid("github_app_not_configured")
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
    if project_id is None:
        await services.mongo.org(access.scope).coll("oauth_states").insert_one(row)
    else:
        scope = await narrow(services.mongo, access.scope, project_id)
        await services.mongo.project(scope).coll("oauth_states").insert_one(row)
    return {"url": url}


async def complete_oauth(
    services: Services, actor: Actor, body: Mapping[str, Any], http: httpx.AsyncClient
) -> dict[str, str | None]:
    """
    The provider sent the browser back to the dashboard, which forwards the query here with the
    user's session. The state must be unused, fresh, and started by this same user.
    """
    provider = body.get("provider")
    state = body.get("state")
    if provider not in KINDS or not isinstance(state, str) or len(state) > 200:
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
    s = services.settings
    code = required_text(body.get("code"), 512, "invalid_code")
    connection = _new(
        access.scope, provider, "oauth" if provider == "linear" else "app", actor, now
    )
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
            connection["account"] = await linear.whoami(linear.api(http, tokens.access, oauth=True))
            connection["_id"] = (
                await _same_account(services, access.scope, connection) or connection["_id"]
            )
            connection["secret_enc"] = seal(services.secrets, connection, "token", tokens.access)
            if tokens.refresh:
                connection["refresh_enc"] = seal(
                    services.secrets, connection, "refresh", tokens.refresh
                )
            if tokens.expires_at:
                connection["token_expires_at"] = tokens.expires_at
        else:
            if body.get("setupAction") == "request":
                raise Invalid("github_install_pending")
            installation = required_text(body.get("installationId"), 20, "invalid_installation")
            if not installation.isdigit():
                raise Invalid("invalid_installation")
            login = await github.verify_installation(
                http,
                code=code,
                installation_id=installation,
                client_id=s.github_app_client_id or "",
                client_secret=s.github_app_client_secret or "",
            )
            connection["account"] = {"id": installation, "name": login}
            connection["config"] = {"installation_id": installation}
            connection["_id"] = (
                await _same_account(services, access.scope, connection) or connection["_id"]
            )
    except TicketError as exc:
        raise Invalid("provider_refused" if exc.auth else "provider_unavailable") from None
    renew = await _same_account(services, access.scope, connection) == connection["_id"]
    saved = await _save(services, actor, access, connection, renew=renew)
    return {
        "orgId": access.scope.org_id,
        "projectId": row.get("project_id"),
        "connectionId": saved["_id"],
    }


# --- using a connection ----------------------------------------------------------------------------


async def linear_token(
    services: Services, conn: dict[str, Any], http: httpx.AsyncClient, *, refresh: bool = False
) -> str:
    """
    The connection's Linear access token. An OAuth token within REFRESH_EARLY of its expiry (or any OAuth
    token, with `refresh`) is refreshed first and the new pair stored on the connection and in `conn`.
    A refresh Linear refuses raises TicketError(auth=True); an outage raises a retryable one.
    """
    expires: datetime | None = conn.get("token_expires_at")
    soon = expires is not None and expires - REFRESH_EARLY < services.clock.now()
    if conn["auth"] == "oauth" and (refresh or soon):
        return await _refresh_linear(services, conn, http)
    return open_(services.secrets, conn, "secret_enc", "token") or ""


async def with_linear_token[T](
    services: Services,
    conn: dict[str, Any],
    http: httpx.AsyncClient,
    call: Callable[[str], Awaitable[T]],
) -> T:
    """`call(token)`; when Linear refuses an OAuth token, it is refreshed once and `call` runs again."""
    token = await linear_token(services, conn, http)
    try:
        return await call(token)
    except TicketError as exc:
        if not (exc.auth and conn["auth"] == "oauth" and conn.get("refresh_enc")):
            raise
    return await call(await linear_token(services, conn, http, refresh=True))


async def _refresh_linear(services: Services, conn: dict[str, Any], http: httpx.AsyncClient) -> str:
    settings = services.settings
    refresh_token = open_(services.secrets, conn, "refresh_enc", "refresh")
    if not refresh_token or not settings.linear_client_id or not settings.linear_client_secret:
        raise TicketError("Linear access expired; reconnect Linear", auth=True)
    now = services.clock.now()
    rows = services.mongo.org(OrgScope(conn["org_id"])).coll("connections")
    try:
        tokens = await linear.refresh(
            http,
            refresh_token=refresh_token,
            client_id=settings.linear_client_id,
            client_secret=settings.linear_client_secret,
            now=now,
        )
    except TicketError:
        # Linear rotates the refresh token: when another delivery of this connection refreshed first, use its.
        fresh = await rows.find_one({"_id": conn["_id"]}, reveal=CONNECTION_SECRETS)
        if fresh is not None and fresh.get("secret_enc") != conn.get("secret_enc"):
            conn.update(fresh)
            return open_(services.secrets, fresh, "secret_enc", "token") or ""
        raise
    update = {
        "secret_enc": seal(services.secrets, conn, "token", tokens.access),
        "refresh_enc": seal(services.secrets, conn, "refresh", tokens.refresh)
        if tokens.refresh
        else None,
        "token_expires_at": tokens.expires_at,
        "updated_at": now,
    }
    await rows.update_one({"_id": conn["_id"]}, {"$set": update})
    conn.update(update)
    return tokens.access


async def github_token(
    services: Services, conn: Mapping[str, Any], http: httpx.AsyncClient
) -> tuple[str, bool]:
    """A token that can read the connection's repositories, and whether it is an App installation's."""
    if conn["auth"] == "pat":
        return open_(services.secrets, conn, "secret_enc", "token") or "", False
    s = services.settings
    if not s.github_app_id or not s.github_app_private_key:
        raise Invalid("github_app_not_configured")
    tokens = github.AppTokens(http, s.github_app_id, s.github_app_private_key)
    return await tokens.token(str(conn["config"]["installation_id"])), True


async def options(
    services: Services,
    access: OrgAccess,
    connection_id: object,
    query: Mapping[str, str],
    http: httpx.AsyncClient,
) -> dict[str, Any]:
    """Live pickers: Linear teams (and a team's labels and projects); GitHub repositories, or one's labels."""
    conn = await _row(services, access.scope, connection_id, reveal=True)
    try:
        if conn["kind"] == "linear":
            oauth = conn["auth"] == "oauth"
            return await with_linear_token(
                services,
                conn,
                http,
                lambda token: linear.options(
                    linear.api(http, token, oauth=oauth), query.get("team")
                ),
            )
        token, app = await github_token(services, conn, http)
        repo = query.get("repo")
        if isinstance(repo, str) and github.REPO.fullmatch(repo):
            # The picker has the repositories already: listing up to 500 again for each choice is slow.
            return {"labels": await github.list_labels(http, token, repo)}
        return {"repos": await github.list_repos(http, token, app=app), "labels": []}
    except TicketError as exc:
        raise Invalid("provider_refused" if exc.auth else "provider_unavailable") from None


async def probe(
    services: Services, conn: dict[str, Any], http: httpx.AsyncClient, repo: str | None = None
) -> dict[str, Any]:
    """
    Whether the stored credentials reach the provider (and `repo`). A failure is the answer, not an error.
    An expired Linear OAuth token is refreshed first, so `auth` means the provider refused the refresh too.
    """
    started = time.monotonic()
    code: int | None = None
    error: str | None = None
    auth = False
    try:
        if conn["kind"] == "linear":
            oauth = conn["auth"] == "oauth"
            await with_linear_token(
                services,
                conn,
                http,
                lambda token: linear.whoami(linear.api(http, token, oauth=oauth)),
            )
        else:
            token, app = await github_token(services, conn, http)
            if repo:
                await github.list_labels(http, token, repo)
            elif app:
                await github.list_repos(http, token, app=True)
            else:
                await github.whoami(http, token)
    except TicketError as exc:
        code, error, auth = exc.status, exc.message, exc.auth
    return {
        "ok": error is None,
        "code": code,
        "latencyMs": int((time.monotonic() - started) * 1000),
        "error": error,
        "auth": auth,
    }


def last_test(
    result: Mapping[str, Any], now: datetime, target: str | None = None
) -> dict[str, Any]:
    """`target` is what a destination's test reached: its repository, or its Linear team."""
    return {
        "target": target,
        "at": now,
        "ok": result["ok"],
        "code": result["code"],
        "latencyMs": result["latencyMs"],
        "error": clean_line(result["error"], 300) if result["error"] else None,
    }


async def test(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    connection_id: object,
    http: httpx.AsyncClient,
) -> dict[str, Any]:
    """
    Checks the credentials and remembers the answer. Credentials the provider refuses make it `error`; for
    Linear OAuth that is only after a refresh was refused too, so an expired access token is not an error.
    """
    conn = await _row(services, access.scope, connection_id, reveal=True)
    result = await probe(services, conn, http)
    now = services.clock.now()
    fields: dict[str, Any] = {"health.last_test": last_test(result, now), "updated_at": now}
    if result["ok"]:
        fields |= {"status": "active", "health.last_ok_at": now}
    elif result["auth"]:
        fields |= {
            "status": "error",
            "health.last_error": clean_line(result["error"], 300),
            "health.last_error_at": now,
        }

    async def body(tx: Tx) -> None:
        await (
            tx.org(access.scope)
            .coll("connections")
            .update_one({"_id": conn["_id"]}, {"$set": fields})
        )
        await audit.record(
            tx,
            access.scope,
            actor_id=actor.user_id,
            via=actor.via,
            action="connection.tested",
            at=now,
            target={"connection_id": conn["_id"], "kind": conn["kind"]},
            meta={"ok": result["ok"], "code": result["code"]},
        )

    await services.mongo.transaction(body)
    return {k: result[k] for k in ("ok", "code", "latencyMs", "error")}


async def mark_error(services: Services, scope: OrgScope, connection_id: str, message: str) -> None:
    """The worker's: the provider refused this connection's credentials, so nothing should try them again."""
    now = services.clock.now()
    await (
        services.mongo.org(scope)
        .coll("connections")
        .update_one(
            {"_id": connection_id},
            {
                "$set": {
                    "status": "error",
                    "health.last_error": message,
                    "health.last_error_at": now,
                    "updated_at": now,
                }
            },
        )
    )


async def disconnect(
    services: Services,
    actor: Actor,
    access: OrgAccess,
    connection_id: object,
    http: httpx.AsyncClient,
) -> None:
    """
    Removes the connection and every destination that sends through it, and cancels what they had queued.
    Linear is told to revoke an OAuth grant; a key or a token is only forgotten, so revoke it at the provider too.
    """
    conn = await _row(services, access.scope, connection_id, reveal=True)
    now = services.clock.now()

    async def body(tx: Tx) -> None:
        org = tx.org(access.scope)
        dests = await org.coll("destinations").find(
            {"connection_id": conn["_id"]}, limit=1000, projection={"project_id": 1, "kind": 1}
        )
        for dest in dests:
            scope = ProjectScope(access.scope.org_id, dest["project_id"])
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
                meta={"connection_id": conn["_id"]},
            )
        await org.coll("connections").delete_one({"_id": conn["_id"]})
        await _audit(
            tx,
            access.scope,
            actor,
            "connection.removed",
            conn["_id"],
            conn,
            now,
            {"destinations": len(dests)},
        )

    await services.mongo.transaction(body)
    if conn["kind"] == "linear" and conn["auth"] == "oauth":
        token = open_(services.secrets, conn, "secret_enc", "token")
        if token:
            await linear.revoke(http, token)


# --- GitHub App events -----------------------------------------------------------------------------


def github_signature_ok(secret: str | None, body: bytes, header: str | None) -> bool:
    if not secret or not header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


async def github_event(services: Services, event: str | None, body: bytes) -> None:
    """An uninstalled or suspended App leaves its connection in `error` until it is installed again."""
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
    rows = services.mongo.system("github_app_webhook").coll("connections")
    if action == "unsuspend":
        await rows.update_many(
            {"config.installation_id": installation},
            {"$set": {"status": "active", "health.last_error": None, "updated_at": now}},
        )
        return
    message = (
        "The GitHub App was uninstalled" if action == "deleted" else "The GitHub App was suspended"
    )
    await rows.update_many(
        {"config.installation_id": installation},
        {
            "$set": {
                "status": "error",
                "health.last_error": message,
                "health.last_error_at": now,
                "updated_at": now,
            }
        },
    )


# --- the operator's migration from the old env-wide tracker -----------------------------------------


async def import_linear(
    services: Services, scope: OrgScope, api_key: str, team_id: str
) -> dict[str, Any]:
    """`python -m app.cli import-env-destination`: LINEAR_API_KEY becomes a connection; returns its row."""
    now = services.clock.now()
    row = _new(scope, "linear", "api_key", Actor("operator", "", None, None, ""), now)
    row.pop("created_by")
    row["account"] = {"name": "Linear (imported)"}
    row["secret_enc"] = seal(services.secrets, row, "token", api_key)
    await (
        services.mongo.org(scope)
        .coll("connections")
        .insert_one({k: v for k, v in row.items() if k != "org_id"})
    )
    return row
