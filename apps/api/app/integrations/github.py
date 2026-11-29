"""
GitHub Issues through a GitHub App (installation tokens, one hour, scoped to the chosen repo) or, as a
fallback, a fine-grained personal access token.

Idempotency: every issue body carries a hidden marker, and every retry first lists the repository's
recent issues (the REST list has no search-index lag) and adopts the one that carries its marker.
"""

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from ..tickets import TicketDraft, TicketError, TicketResult
from ..tickets.base import is_retryable_status, parse_retry_after

API = "https://api.github.com"
OAUTH_TOKEN_URL = "https://github.com/login/oauth/access_token"
_MAX_BODY = 60_000
# A late retry in a busy repository looks this far back (pages of 100 issues changed since it was queued).
LOOKUP_PAGES = 10
# The picker lists up to this many pages of 100 repositories or labels.
LIST_PAGES = 5
TEST_TITLE = "Showbug test issue"
TEST_BODY = (
    "Opened by **Send test issue** in Showbug, to check that reports can become issues here, "
    "and closed straight away. Safe to delete."
)
_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def marker(delivery_id: str) -> str:
    return f"<!-- showbug-delivery:{delivery_id} -->"


def install_url(slug: str, state: str) -> str:
    return f"https://github.com/apps/{slug}/installations/new?{urlencode({'state': state})}"


def app_jwt(app_id: str, private_key: str, now: float | None = None) -> str:
    issued = int(time.time() if now is None else now) - 60
    return jwt.encode(
        {"iat": issued, "exp": issued + 540, "iss": app_id}, private_key, algorithm="RS256"
    )


def _refusal(status: int, what: str, repo: str | None) -> str | None:
    """What a refusal that trying again cannot fix means, for the person who can fix it."""
    where = repo or "this repository"
    if status == 401:
        return "GitHub refused the token. Reconnect GitHub with a token that works"
    if status == 403:
        if what.startswith("issue"):
            verb = "close" if "close" in what else "create"
            return f"The token can't {verb} issues in {where}. Give it Issues: Read and write."
        return f"The token can't read {where}"
    if status == 404:
        return f"Repository {where} not found or not visible to this token"
    if status == 422:
        return "GitHub refused the issue (check that the labels exist)"
    return None


def _error(response: httpx.Response, what: str, repo: str | None = None) -> TicketError:
    """
    A rate limit (429; a 403 with no requests left, a Retry-After or GitHub's "secondary rate limit") or a 5xx is
    tried again, when GitHub says. Any other 401, 403, 404 or 422 is final. Every answer carries
    x-ratelimit-reset, so it is a wait only when the limit is spent.
    """
    status = response.status_code
    spent = response.headers.get("x-ratelimit-remaining") == "0"
    secondary = status == 403 and "secondary rate limit" in response.text.lower()
    retry_after = parse_retry_after(response)
    if spent and retry_after is None and response.headers.get("x-ratelimit-reset", "").isdigit():
        retry_after = max(0.0, float(response.headers["x-ratelimit-reset"]) - time.time())
    limited = status == 429 or retry_after is not None or (status == 403 and (spent or secondary))
    if limited or is_retryable_status(status):
        return TicketError(
            f"GitHub {what}: HTTP {status}", retryable=True, retry_after=retry_after, status=status
        )
    words = _refusal(status, what, repo)
    return TicketError(
        f"{words} (HTTP {status})" if words else f"GitHub {what}: HTTP {status}",
        auth=status == 401,
        status=status,
        final=words is not None,
    )


async def _call(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    token: str,
    what: str,
    repo: str | None = None,
    **kw: Any,
) -> Any:
    try:
        response = await client.request(
            method, url, headers={**_HEADERS, "Authorization": f"Bearer {token}"}, **kw
        )
    except httpx.HTTPError as exc:
        raise TicketError(f"GitHub {what} failed: {type(exc).__name__}", retryable=True) from None
    if response.status_code >= 400:
        raise _error(response, what, repo)
    return response.json() if response.content else None


class AppTokens:
    """Mints installation tokens and caches each until five minutes before it expires."""

    def __init__(self, client: httpx.AsyncClient, app_id: str, private_key: str):
        self._client, self._app_id, self._key = client, app_id, private_key
        self._cache: dict[tuple[str, str | None], tuple[str, float]] = {}

    async def token(self, installation_id: str, repo_id: str | None = None) -> str:
        cached = self._cache.get((installation_id, repo_id))
        if cached and cached[1] - 300 > time.time():
            return cached[0]
        body = {"repository_ids": [int(repo_id)]} if repo_id and repo_id.isdigit() else None
        data = await _call(
            self._client,
            "POST",
            f"{API}/app/installations/{installation_id}/access_tokens",
            app_jwt(self._app_id, self._key),
            "installation token",
            json=body,
        )
        token = str(data["token"])
        expires = datetime.fromisoformat(str(data["expires_at"]).replace("Z", "+00:00")).timestamp()
        self._cache[(installation_id, repo_id)] = (token, expires)
        return token


async def verify_installation(
    client: httpx.AsyncClient,
    *,
    code: str,
    installation_id: str,
    client_id: str,
    client_secret: str,
) -> str:
    """
    The `installation_id` on the setup redirect is just a query parameter. Exchange the user's code and
    accept it only if the installation is one this GitHub user can access. Returns the account login.
    """
    try:
        response = await client.post(
            OAUTH_TOKEN_URL,
            data={"client_id": client_id, "client_secret": client_secret, "code": code},
            headers={"Accept": "application/json"},
        )
    except httpx.HTTPError as exc:
        raise TicketError(f"GitHub OAuth failed: {type(exc).__name__}", retryable=True) from None
    user_token = response.json().get("access_token") if response.status_code == 200 else None
    if not isinstance(user_token, str):
        raise TicketError("GitHub refused the authorization", auth=True)
    for page in range(1, 11):
        data = await _call(
            client,
            "GET",
            f"{API}/user/installations",
            user_token,
            "user installations",
            params={"per_page": 100, "page": page},
        )
        found = data.get("installations") or []
        for inst in found:
            if str(inst.get("id")) == installation_id:
                return str((inst.get("account") or {}).get("login") or "GitHub")
        if len(found) < 100:
            break
    raise TicketError("this GitHub installation is not one you can access", auth=True)


async def _pages(
    client: httpx.AsyncClient, url: str, token: str, what: str, repo: str | None = None
) -> list[dict[str, Any]]:
    """Up to LIST_PAGES pages of 100. An App's repository list is wrapped in `repositories`."""
    found: list[dict[str, Any]] = []
    for page in range(1, LIST_PAGES + 1):
        data = await _call(
            client, "GET", url, token, what, repo, params={"per_page": 100, "page": page}
        )
        items = (data.get("repositories") if isinstance(data, dict) else data) or []
        found += [x for x in items if isinstance(x, dict)]
        if len(items) < 100:
            break
    return found


def _can_open_issues(repo: Mapping[str, Any]) -> bool:
    """A token's own listing has every repository it can see; it opens issues only where it can push."""
    perms = repo.get("permissions")
    writable = not isinstance(perms, dict) or bool(perms.get("push") or perms.get("admin"))
    return bool(repo.get("has_issues", True)) and writable


async def list_repos(client: httpx.AsyncClient, token: str, *, app: bool) -> list[dict[str, str]]:
    """The repositories issues can be opened in, by name. An App's are the ones it was installed on."""
    url = f"{API}/installation/repositories" if app else f"{API}/user/repos"
    repos = [
        {"id": str(r["id"]), "name": str(r["full_name"])}
        for r in await _pages(client, url, token, "repositories")
        if _can_open_issues(r)
    ]
    return sorted(repos, key=lambda r: r["name"].lower())


async def list_labels(client: httpx.AsyncClient, token: str, repo: str) -> list[dict[str, str]]:
    labels = await _pages(client, f"{API}/repos/{repo}/labels", token, "labels", repo)
    return [{"id": str(x["name"]), "name": str(x["name"])} for x in labels]


async def test_issue(
    client: httpx.AsyncClient, token: str, repo: str, labels: list[str]
) -> tuple[TicketResult, str | None]:
    """Opens a test issue with `labels` and closes it. The issue, and why it could not be closed, if it could not."""
    payload: dict[str, Any] = {"title": TEST_TITLE, "body": TEST_BODY}
    if labels:
        payload["labels"] = labels
    url = f"{API}/repos/{repo}/issues"
    issue = await _call(client, "POST", url, token, "issue create", repo, json=payload)
    try:
        await _call(
            client,
            "PATCH",
            f"{url}/{issue.get('number')}",
            token,
            "issue close",
            repo,
            json={"state": "closed", "state_reason": "not_planned"},
        )
    except TicketError as exc:
        return _result(repo, issue), exc.message
    return _result(repo, issue), None


async def whoami(client: httpx.AsyncClient, token: str) -> str:
    data = await _call(client, "GET", f"{API}/user", token, "user")
    return str(data.get("login") or "GitHub")


@dataclass
class GitHubSink:
    client: httpx.AsyncClient
    token: str
    repo: str  # owner/name
    labels: list[str]

    async def find(self, delivery_id: str, since: datetime) -> TicketResult | None:
        """The issue this delivery made, looked for in what changed since: up to LOOKUP_PAGES pages of 100."""
        tag = marker(delivery_id)
        for page in range(1, LOOKUP_PAGES + 1):
            data = await _call(
                self.client,
                "GET",
                f"{API}/repos/{self.repo}/issues",
                self.token,
                "issue lookup",
                repo=self.repo,
                params={
                    "state": "all",
                    "sort": "created",
                    "direction": "desc",
                    "per_page": 100,
                    "page": page,
                    "since": since.isoformat().replace("+00:00", "Z"),
                },
            )
            issues = data or []
            for issue in issues:
                if tag in str(issue.get("body") or ""):
                    return _result(self.repo, issue)
            if len(issues) < 100:
                break
        return None

    async def create(
        self, draft: TicketDraft, *, delivery_id: str, since: datetime, look_first: bool
    ) -> TicketResult:
        if look_first and (found := await self.find(delivery_id, since)) is not None:
            return found
        body = f"{draft.body_markdown[:_MAX_BODY]}\n\n{marker(delivery_id)}"
        payload: dict[str, Any] = {"title": draft.title, "body": body}
        if self.labels:
            payload["labels"] = self.labels
        issue = await _call(
            self.client,
            "POST",
            f"{API}/repos/{self.repo}/issues",
            self.token,
            "issue create",
            repo=self.repo,
            json=payload,
        )
        return _result(self.repo, issue)


def _result(repo: str, issue: dict) -> TicketResult:
    return TicketResult(external_id=f"{repo}#{issue.get('number')}", url=issue.get("html_url"))
