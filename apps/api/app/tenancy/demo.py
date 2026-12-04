"""
The public no-signup demo (docs/public-demo.md): one project marked `public_demo`, whose sessions anyone may start
from showbugai.com/demo, and whose reports become public GitHub issues.

- A visitor gets a capability token when their session starts (`new_view_token`); only its hash is stored. With it,
  and only for a session of a demo project, `public_view` shows them their own report, redacted: no video, no replay,
  no address, no browser beyond its name.
- `check_challenge` is the optional Cloudflare Turnstile check before a demo session starts.
- `setup` makes the demo's organisation, project and key with the app's own code, for `python -m app.cli demo-setup`.
"""

import hashlib
import hmac
import logging
import secrets
from typing import Any, Final

import httpx

from ..state import Services
from . import accounts, orgs, projects
from .dashboard_auth import Actor, OrgAccess
from .limits import DEMO_MAX_SESSION_SECONDS, DEMO_SESSIONS_PER_IP_HOUR
from .scope import OrgScope, ProjectScope

log = logging.getLogger("showbug.demo")

TURNSTILE_URL: Final = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
# Demo sessions and their recordings go after this long (an org's `retention_hours`, app/tenancy/lifecycle.py).
DEFAULT_RETENTION_HOURS: Final = 24
MAX_RETENTION_HOURS: Final = (
    240  # the owner's shortest choice is 10 days: anything longer is an ordinary org
)


def new_view_token() -> tuple[str, str]:
    """A capability token for the visitor's browser and the hash the session row keeps."""
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_matches(row: dict[str, Any], token: object) -> bool:
    stored = row.get("view_token_hash")
    if not isinstance(stored, str) or not isinstance(token, str) or not token or len(token) > 100:
        return False
    return hmac.compare_digest(stored, token_hash(token))


async def check_challenge(
    client: httpx.AsyncClient, secret: str | None, token: object, address: str
) -> bool:
    """Cloudflare Turnstile's verdict on the token the demo page sent. No secret set: there is no check."""
    if not secret:
        return True
    if not isinstance(token, str) or not token or len(token) > 2048:
        return False
    try:
        response = await client.post(
            TURNSTILE_URL,
            data={"secret": secret, "response": token, "remoteip": address},
            timeout=10,
        )
        return response.status_code == 200 and response.json().get("success") is True
    except (httpx.HTTPError, ValueError):
        log.warning("the Turnstile check could not be made")
        return False  # closed: the demo spends our money


def _text(value: object, n: int) -> str:
    return str(value or "")[:n]


def public_view(row: dict[str, Any]) -> dict[str, Any]:
    """What the visitor who made this report sees of it. Built field by field, so nothing else can leak."""
    draft = row.get("ticket_draft") or {}
    ctx = row.get("context") or {}
    status = row.get("ticket_status")
    created = status == "created" and str(row.get("ticket_url") or "").startswith("https://")
    return {
        "status": "recording" if row.get("status") == "active" else "ended",
        "title": _text(draft.get("title"), 200) or None,
        "summary": _text(row.get("summary") or draft.get("summary"), 2000) or None,
        "expected": _text(draft.get("expected"), 600),
        "actual": _text(draft.get("actual"), 600),
        "reproSteps": [_text(s, 300) for s in (row.get("repro_steps") or [])[:20]],
        "transcript": [
            {
                "role": "agent" if t.get("role") == "agent" else "user",
                "text": _text(t.get("text"), 4000),
            }
            for t in (row.get("transcript") or [])[:200]
            if isinstance(t, dict)
        ],
        "consoleErrors": [
            {"level": _text(e.get("level"), 20), "message": _text(e.get("message"), 1000)}
            for e in (ctx.get("consoleErrors") or [])[:20]
            if isinstance(e, dict)
        ],
        "failedRequests": [
            {
                "method": _text(r.get("method"), 10),
                "url": _text(r.get("url"), 300),
                "status": r.get("status") if isinstance(r.get("status"), int) else 0,
            }
            for r in (ctx.get("failedRequests") or [])[:20]
            if isinstance(r, dict)
        ],
        "browser": _text((row.get("env") or {}).get("browser"), 40) or None,
        "issue": {
            # pending, created, skipped (moderation or nothing said) or failed; the link only once it exists
            "status": status or "none",
            "url": row["ticket_url"] if created else None,
            "reason": _text(row.get("ticket_skip_reason"), 40) or None,
        },
    }


async def setup(
    services: Services,
    email: str,
    origin: str,
    *,
    public_key: str | None = None,
    retention_hours: int = DEFAULT_RETENTION_HOURS,
) -> dict[str, str]:
    """
    The demo's organisation ("Showbug demo", owned by `email`), its project ("Northwind Billing", allowing `origin`)
    and key, marked `public_demo`, with the demo's limits stored and its retention in hours. `public_key` chooses the
    key's value, for a test stack's fixed key; refused in production. A key that already exists is reported, not made.
    """
    if public_key is not None:
        if services.settings.is_production:
            raise ValueError("a chosen key is for test stacks only")
        found = (
            await services.mongo.system("sdk_key_lookup")
            .coll("project_keys")
            .find_one({"public_key": public_key})
        )
        if found is not None:
            return {
                "orgId": found["org_id"],
                "projectId": found["project_id"],
                "publicKey": public_key,
            }
    if not 1 <= retention_hours <= MAX_RETENTION_HOURS:
        raise ValueError(f"retention_hours must be 1 to {MAX_RETENTION_HOURS}")
    user = await accounts.find_or_create(services, accounts.check_email(email))
    actor = Actor(user["_id"], user["email"], user.get("name"), None, token_id="cli")
    org = await orgs.create_org(services, actor, "Showbug demo")
    scope = OrgScope(org["id"])
    access = OrgAccess(
        scope, "owner", await services.mongo.org(scope).coll("orgs").find_one({}) or {}
    )
    made = await projects.create_project(services, actor, access, "Northwind Billing", [origin])
    project_scope = ProjectScope(scope.org_id, made["id"])
    limits = {
        "max_session_seconds": DEMO_MAX_SESSION_SECONDS,
        "max_sessions_per_hour": 30,
        "max_sessions_per_month": 1000,
        "max_sessions_per_ip_hour": DEMO_SESSIONS_PER_IP_HOUR,
    }
    await (
        services.mongo.org(scope)
        .coll("projects")
        .update_one({"_id": made["id"]}, {"$set": {"public_demo": True, "limits": limits}})
    )
    await (
        services.mongo.org(scope)
        .coll("orgs")
        .update_one({}, {"$set": {"retention_hours": retention_hours}})
    )
    key = made["keys"][0]["publicKey"]
    if public_key is not None:
        # Keys are immutable: the chosen one is a key of its own, and the default is revoked.
        chosen = {**projects._key_doc("Test stack", services.clock.now()), "public_key": public_key}
        await services.mongo.project(project_scope).coll("project_keys").insert_one(chosen)
        await projects.revoke_key(services, actor, access, made["id"], made["keys"][0]["id"])
        key = public_key
    return {"orgId": scope.org_id, "projectId": made["id"], "publicKey": key}
