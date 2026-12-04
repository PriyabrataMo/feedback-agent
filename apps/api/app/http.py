import json
import re
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.datastructures import State

from . import logs
from .projects import Project
from .tenancy.limits import DEMO_MAX_SESSION_SECONDS, DEMO_SESSIONS_PER_IP_HOUR
from .tenancy.origins import origin_allowed


def cors_headers(origin: str | None) -> dict[str, str]:
    """CORS for the public SDK endpoints: the Origin is reflected only after an allow-list check."""
    return {
        "Access-Control-Allow-Origin": origin or "",
        "Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type, X-Public-Key",
        "Access-Control-Max-Age": "600",
        "Vary": "Origin",
    }


def jsend(body: object, status: int, origin: str | None) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers=cors_headers(origin) if origin else None)


class ApiError(Exception):
    def __init__(self, status: int, code: str, origin: str | None = None):
        self.status, self.code, self.origin = status, code, origin


async def origin_known(state: State, origin: str | None) -> bool:
    """Whether some project allows this Origin: enough for a preflight, never for the request itself."""
    if not origin:
        return False
    if origin in state.projects.all_origins():
        return True
    sdk_keys = getattr(state, "sdk_keys", None)
    return sdk_keys is not None and await sdk_keys.origin_known(origin)


async def origin_refused(state: State, origin: str | None) -> ApiError:
    """
    The 403 for an Origin this key does not allow. Like `invalid_key` it carries CORS headers only for an origin
    some project allows, the only ones a browser's preflight lets through, so a widget on a site that used the
    wrong key can tell its visitor why. Any other origin never gets this far from a browser, and gets nothing.
    """
    return ApiError(
        403, "origin_not_allowed", origin if await origin_known(state, origin) else None
    )


@dataclass
class Authed:
    project: Project
    origin: str

    def __post_init__(self) -> None:
        logs.bind(org=self.project.org_id, project=self.project.id)  # on this request's log line


async def authenticate_sdk(request: Request) -> Authed:
    """
    Public-key auth + server-side origin allow-list. The SDK can be tampered with, so this is the
    real gate (docs/architecture.md "Abuse"). Failures carry no CORS headers, except a dead key or an origin
    the key does not allow, from an origin some project does allow, so the widget can tell its user why.

    A key is looked up in the built-in dev project first (development only has one), then among the
    keys organisations created in the dashboard. A revoked key, a suspended project and a suspended
    organisation all look like a key that does not exist.
    """
    origin = request.headers.get("origin")
    public_key = request.headers.get("x-public-key")
    state = request.app.state
    project = state.projects.by_public_key(public_key)
    if project is not None:
        if not origin or origin not in project.allowed_origins:
            raise await origin_refused(state, origin)
        return Authed(project, origin)
    sdk_keys = getattr(state, "sdk_keys", None)
    found = await sdk_keys.resolve(public_key) if sdk_keys is not None else None
    if found is None:
        raise ApiError(401, "invalid_key", origin if await origin_known(state, origin) else None)
    if not origin or not origin_allowed(origin, found.allowed_origins):
        raise await origin_refused(state, origin)
    demo = found.public_demo  # the demo's limits hold whatever its stored ones say
    project = Project(
        id=found.project_id,
        public_key=found.public_key,
        allowed_origins=found.allowed_origins,
        max_session_seconds=min(found.max_session_seconds, DEMO_MAX_SESSION_SECONDS)
        if demo
        else found.max_session_seconds,
        max_sessions_per_hour=found.max_sessions_per_hour,
        max_sessions_per_month=found.max_sessions_per_month,
        max_sessions_per_ip_hour=min(found.max_sessions_per_ip_hour, DEMO_SESSIONS_PER_IP_HOUR)
        if demo
        else found.max_sessions_per_ip_hour,
        org_id=found.org_id,
        public_demo=demo,
    )
    return Authed(project, origin)


MAX_JSON_BODY_BYTES = 256_000


async def read_body(request: Request, limit: int) -> bytes:
    """Reads the body but stops as soon as it exceeds `limit` (also covers chunked uploads with no Content-Length)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise ApiError(413, "too_large", request.headers.get("origin"))
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ApiError(413, "too_large", request.headers.get("origin"))
        chunks.append(chunk)
    return b"".join(chunks)


def _reject_constant(name: str):
    raise ValueError(f"non-finite number {name}")


def parse_json(raw: bytes):
    """json.loads that also rejects NaN/Infinity and absurd nesting; raises ValueError for all bad input."""
    try:
        return json.loads(raw, parse_constant=_reject_constant)
    except RecursionError:
        raise ValueError("too deeply nested") from None


# JSON may escape half a UTF-16 surrogate pair ("\ud83d") and json.loads keeps it; no UTF-8 can encode one, so
# MongoDB refuses a whole write that holds one, and a response that echoes one cannot be sent.
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _mended(text: str) -> str:
    return _LONE_SURROGATE.sub("\ufffd", text)


def mend_surrogates(value: Any) -> Any:
    """
    Parsed JSON with each lone surrogate, in a string or a key, replaced by U+FFFD; lists and objects are mended in
    place. For bodies whose text is stored. Iterative, so a deeply nested body cannot exhaust the stack.
    """
    if isinstance(value, str):
        return _mended(value)
    todo = [value]
    while todo:
        node = todo.pop()
        if isinstance(node, list):
            for i, item in enumerate(node):
                if isinstance(item, str):
                    node[i] = _mended(item)
                elif isinstance(item, (list, dict)):
                    todo.append(item)
        elif isinstance(node, dict):
            for key in list(node):
                item = node[key]
                if isinstance(item, str):
                    item = _mended(item)
                elif isinstance(item, (list, dict)):
                    todo.append(item)
                if isinstance(key, str) and _LONE_SURROGATE.search(key):
                    del node[key]
                    key = _mended(key)
                node[key] = item
    return value


async def read_json(request: Request, limit: int = MAX_JSON_BODY_BYTES) -> dict:
    """
    Lenient body parse: anything that isn't a JSON object becomes {} and fails field validation. Its text is
    mended (`mend_surrogates`), as what is read here gets stored.
    """
    try:
        body = parse_json(await read_body(request, limit))
    except ValueError:
        return {}
    return mend_surrogates(body) if isinstance(body, dict) else {}


def as_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
