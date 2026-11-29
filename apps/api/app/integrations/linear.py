"""
Linear: OAuth 2.0 (authorization code + PKCE, `actor=app`, refresh tokens) or a pasted personal API key.
Issue creation itself is app/tickets/linear.py (deterministic issue id = idempotent create).
"""

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from ..tenancy.ids import new_id
from ..tickets import TicketDraft, TicketError, TicketResult
from ..tickets.linear import LinearSink, issue_uuid

AUTHORIZE_URL = "https://linear.app/oauth/authorize"
TOKEN_URL = "https://api.linear.app/oauth/token"
REVOKE_URL = "https://api.linear.app/oauth/revoke"
SCOPES = "read,issues:create"

_WHO = "query { viewer { id name } organization { id name urlKey } }"
_TEAMS = "query { teams(first: 100) { nodes { id key name } } }"
_TEAM_OPTIONS = """
query TeamOptions($team: String!) {
  team(id: $team) {
    labels(first: 250) { nodes { id name } }
    projects(first: 100) { nodes { id name } }
  }
}
"""


_ARCHIVE = "mutation ArchiveIssue($id: String!) { issueArchive(id: $id) { success } }"
TEST_TITLE = "Showbug test issue"
TEST_BODY = (
    "Opened by **Send test issue** in Showbug, to check that reports can become issues here, "
    "and archived straight away. Safe to delete."
)


@dataclass(frozen=True, slots=True)
class Tokens:
    access: str
    refresh: str | None
    expires_at: datetime | None


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    return verifier, challenge.decode()


def authorize_url(*, client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPES,
        "state": state,
        "actor": "app",
        "prompt": "consent",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


async def _token_call(client: httpx.AsyncClient, form: dict[str, str], now: datetime) -> Tokens:
    try:
        response = await client.post(TOKEN_URL, data=form, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise TicketError(
            f"Linear token request failed: {type(exc).__name__}", retryable=True
        ) from None
    if response.status_code >= 500 or response.status_code == 429:
        raise TicketError(f"Linear token endpoint HTTP {response.status_code}", retryable=True)
    body = (
        response.json()
        if response.headers.get("content-type", "").startswith("application/json")
        else {}
    )
    access = body.get("access_token") if isinstance(body, dict) else None
    if response.status_code != 200 or not isinstance(access, str):
        raise TicketError(
            f"Linear refused the authorization (HTTP {response.status_code})", auth=True
        )
    expires_in = body.get("expires_in")
    return Tokens(
        access=access,
        refresh=body.get("refresh_token") if isinstance(body.get("refresh_token"), str) else None,
        expires_at=now + timedelta(seconds=int(expires_in))
        if isinstance(expires_in, int)
        else None,
    )


async def exchange_code(
    client: httpx.AsyncClient,
    *,
    code: str,
    verifier: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
    now: datetime,
) -> Tokens:
    return await _token_call(
        client,
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "client_secret": client_secret,
        },
        now,
    )


async def refresh(
    client: httpx.AsyncClient,
    *,
    refresh_token: str,
    client_id: str,
    client_secret: str,
    now: datetime,
) -> Tokens:
    tokens = await _token_call(
        client,
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
            "client_secret": client_secret,
        },
        now,
    )
    return tokens if tokens.refresh else Tokens(tokens.access, refresh_token, tokens.expires_at)


async def revoke(client: httpx.AsyncClient, token: str) -> None:
    """Best effort: a disconnect must not fail because Linear is unreachable."""
    try:
        await client.post(REVOKE_URL, data={"token": token}, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        pass


def api(client: httpx.AsyncClient, token: str, *, oauth: bool) -> LinearSink:
    return LinearSink(api_key=token, team_id="", client=client, attempts=1, bearer=oauth)


async def whoami(sink: LinearSink) -> dict[str, str]:
    data = await sink.query(_WHO)
    org = data.get("organization") or {}
    viewer = data.get("viewer") or {}
    return {
        "id": str(org.get("id") or ""),
        "name": str(org.get("name") or viewer.get("name") or "Linear"),
    }


def _nodes(value: Any) -> list[dict[str, str]]:
    nodes = value.get("nodes") if isinstance(value, dict) else None
    return [
        {k: str(n.get(k) or "") for k in ("id", "key", "name") if k in n}
        for n in (nodes if isinstance(nodes, list) else [])
        if isinstance(n, dict) and n.get("id")
    ]


async def options(sink: LinearSink, team_id: str | None) -> dict[str, Any]:
    teams = _nodes((await sink.query(_TEAMS)).get("teams"))
    out: dict[str, Any] = {"teams": teams, "labels": [], "projects": []}
    if team_id:
        team = (await sink.query(_TEAM_OPTIONS, {"team": team_id})).get("team") or {}
        out["labels"] = _nodes(team.get("labels"))
        out["projects"] = _nodes(team.get("projects"))
    return out


async def test_issue(
    client: httpx.AsyncClient, token: str, *, oauth: bool, config: dict[str, Any]
) -> tuple[TicketResult, str | None]:
    """
    Opens a test issue in the destination's team, with its labels and project, and archives it. The issue, and
    why it could not be archived, if it could not (an OAuth grant may create issues but not change them).
    """
    key = new_id("dlv")
    sink = LinearSink(
        api_key=token,
        team_id=str(config["team_id"]),
        label_ids=[str(x) for x in config.get("label_ids") or []],
        project_id=config.get("linear_project_id") or None,
        client=client,
        attempts=1,
        bearer=oauth,
    )
    draft = TicketDraft(
        project_id="",
        session_id="test",
        idempotency_key=key,
        title=TEST_TITLE,
        body_markdown=TEST_BODY,
        summary="",
        repro_steps=[],
        severity="low",
        area="",
        page_url="",
        recording_url="",
        source="fallback",
    )
    result = await sink.create(draft)
    try:
        done = (await sink.query(_ARCHIVE, {"id": issue_uuid(key)})).get("issueArchive") or {}
    except TicketError as exc:
        return result, exc.message
    return result, None if done.get("success") else "Linear did not archive it"
