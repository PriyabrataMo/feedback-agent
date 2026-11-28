"""
What every control-plane route shares: the body, the caller, the access it needs, idempotency and paging.

A route states what it needs once, in its signature. `access: ProjectsWrite` means "an API token holding
projects:write, or a signed-in user, who in either case is an admin of the org in the URL". `org_access`
enforces that declaration; the OpenAPI document (app/openapi.py) and the MCP tool list (app/mcp.py) read
the same one, so what is documented cannot drift from what is enforced. A route that declares no scope
(`TokensAdmin`) is for signed-in users alone.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Header, Query, Request, Response

from .. import pagination
from ..state import Services, ServicesDep
from ..tenancy import idempotency
from ..tenancy.dashboard_auth import Actor, OrgAccess, Role, authenticate, org_access
from ..tenancy.errors import DomainError, Forbidden, Invalid, RateLimited

MAX_BODY_BYTES = 16_384


def no_store(response: Response) -> None:
    # Every answer here is about one signed-in user or token; no cache may keep it.
    response.headers["Cache-Control"] = "no-store"


async def capped_body(request: Request, limit: int) -> bytes:
    """The body, read only as far as `limit`: a declared or a streamed excess is refused before it is held."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise DomainError("too_large", status=413)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > limit:
            raise DomainError("too_large", status=413)
    return bytes(raw)


def _parse(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as error:
        raise Invalid() from error
    if not isinstance(parsed, dict):
        raise Invalid()
    return parsed


async def _body(request: Request) -> dict[str, Any]:
    return _parse(await capped_body(request, MAX_BODY_BYTES))


Body = Annotated[dict[str, Any], Depends(_body)]


def body_up_to(limit: int) -> Any:
    """A JSON object body that may be larger than the usual 16 KiB: for the one route that takes a page's HTML."""

    async def read(request: Request) -> dict[str, Any]:
        return _parse(await capped_body(request, limit))

    return Depends(read)


async def _credential(request: Request, response: Response, services: ServicesDep) -> Actor:
    """Who is calling. An API token also spends from its own rate limit, and says what is left."""
    # The org in the URL, if any, is looked up together with the user (see `authenticate`).
    actor = await authenticate(
        services, request.headers.get("authorization"), request.path_params.get("org_id")
    )
    grant = actor.api_token
    if grant is not None:
        decision = services.token_limiter.hit(grant.id)
        if not decision.allowed:
            raise RateLimited(retry_after=decision.retry_after, headers=decision.headers())
        response.headers.update(decision.headers())
    return actor


ActorDep = Annotated[Actor, Depends(_credential)]


async def signed_in(actor: ActorDep) -> Actor:
    """A person at a browser, not an API token (which the OpenAPI builder reads as 'session only')."""
    if actor.api_token is not None:
        raise Forbidden("session_required")
    return actor


SessionActorDep = Annotated[Actor, Depends(signed_in)]


@dataclass(frozen=True, slots=True)
class Needs:
    """The access a route requires in the org its URL names: a minimum role and, for API tokens, a scope."""

    scope: str | None  # None: signed-in users only
    role: Role

    async def __call__(self, org_id: str, actor: ActorDep, services: ServicesDep) -> OrgAccess:
        return await org_access(services, actor, org_id, self.role, self.scope)


def _needs(scope: str | None, role: Role) -> Any:
    return Depends(Needs(scope, role))


OrgRead = Annotated[OrgAccess, _needs("org:read", "viewer")]
OrgWrite = Annotated[OrgAccess, _needs("org:write", "admin")]
MembersRead = Annotated[OrgAccess, _needs("members:read", "viewer")]
InvitesRead = Annotated[OrgAccess, _needs("members:read", "admin")]
MembersWrite = Annotated[OrgAccess, _needs("members:write", "admin")]
# Anyone may leave an org; removing someone else is checked inside.
MemberLeave = Annotated[OrgAccess, _needs("members:write", "viewer")]
AuditRead = Annotated[OrgAccess, _needs("audit:read", "admin")]
ProjectsRead = Annotated[OrgAccess, _needs("projects:read", "viewer")]
ProjectsWrite = Annotated[OrgAccess, _needs("projects:write", "admin")]
KeysRead = Annotated[OrgAccess, _needs("keys:read", "viewer")]
KeysWrite = Annotated[OrgAccess, _needs("keys:write", "admin")]
IntegrationsRead = Annotated[OrgAccess, _needs("integrations:read", "viewer")]
IntegrationsLookup = Annotated[OrgAccess, _needs("integrations:read", "admin")]
IntegrationsWrite = Annotated[OrgAccess, _needs("integrations:write", "admin")]
SessionsRead = Annotated[OrgAccess, _needs("sessions:read", "viewer")]
# Triage, sharing, sending to a tracker and saved views: the day-to-day work of a member, not of a viewer.
SessionsWrite = Annotated[OrgAccess, _needs("sessions:write", "member")]
# Comments and @mentions on a session: anyone who can see it reads them, a member writes them.
CommentsRead = Annotated[OrgAccess, _needs("comments:read", "viewer")]
CommentsWrite = Annotated[OrgAccess, _needs("comments:write", "member")]
# The caller's own email notification choices: a token acts as the person who made it.
NotificationsRead = Annotated[OrgAccess, _needs("notifications:read", "viewer")]
NotificationsWrite = Annotated[OrgAccess, _needs("notifications:write", "viewer")]
# Erasing a recording is for signed-in admins and owners. No scope exists for it, so no API token can.
SessionsDelete = Annotated[OrgAccess, _needs(None, "admin")]
TokensAdmin = Annotated[OrgAccess, _needs(None, "admin")]
# Listing tokens is open to a token that holds `tokens:read`; making and revoking them stay with `TokensAdmin`.
TokensRead = Annotated[OrgAccess, _needs("tokens:read", "admin")]
# The organisation's own settings, and deleting it: signed-in people only (no scope is declared, so no API token).
OrgAdmin = Annotated[OrgAccess, _needs(None, "admin")]
OrgOwner = Annotated[OrgAccess, _needs(None, "owner")]


# --- idempotency ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Idem:
    """`await idem.run(access, lambda: create(...))`: the create, once per `Idempotency-Key`."""

    services: Services
    actor: Actor
    response: Response
    key: str | None
    fingerprint: str

    async def run(
        self,
        access: OrgAccess,
        fn: Callable[[], Awaitable[dict[str, Any]]],
        *,
        redact: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """`redact` names one-time secrets in the answer that a replay must leave out."""
        answer, replayed = await idempotency.run(
            self.services,
            self.actor,
            access,
            key=self.key,
            fingerprint=self.fingerprint,
            fn=fn,
            redact=redact,
        )
        if replayed:
            self.response.headers["Idempotent-Replayed"] = "true"
        return answer


async def _idempotency(
    request: Request,
    response: Response,
    services: ServicesDep,
    actor: ActorDep,
    body: Body,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            description="Makes a retried create safe: the same key and request return the first "
            "answer instead of creating a second resource. 1 to 128 of A-Z a-z 0-9 . _ : -",
        ),
    ] = None,
) -> Idem:
    fingerprint = idempotency.request_fingerprint(request.method, request.url.path, body)
    return Idem(services, actor, response, idempotency_key, fingerprint)


IdemDep = Annotated[Idem, Depends(_idempotency)]


# --- paging -----------------------------------------------------------------------------------------


def paged(default: int, maximum: int = 200) -> Any:
    """`?limit=&cursor=` for a list that grows (app/pagination.py)."""

    def page(
        limit: Annotated[
            int | None,
            Query(ge=1, le=maximum, description=f"Page size, 1 to {maximum} (default {default})."),
        ] = None,
        cursor: Annotated[
            str | None,
            Query(description="`nextCursor` from the previous page; omit for the first page."),
        ] = None,
    ) -> pagination.Page:
        return pagination.parse(limit, cursor, default=default)

    return Depends(page)


SessionsPage = Annotated[pagination.Page, paged(200)]
AuditPage = Annotated[pagination.Page, paged(100)]
DeliveriesPage = Annotated[pagination.Page, paged(100)]
