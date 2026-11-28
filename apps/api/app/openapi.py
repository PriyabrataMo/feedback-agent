"""
The management API's OpenAPI 3.1 document, served at `/api/v1/openapi.json`.

FastAPI writes the paths from the real routes, so a route and its documentation cannot disagree about whether
the route exists. A route is part of the machine API when it declares an `operation_id` (`api_docs.op`), so
the widget's data plane, the health checks and the browser sign-in flows stay out of it. This module adds what
FastAPI cannot know: the security scheme, the scope and role each operation needs (read from the `Needs` its
route depends on, never written twice), the destructive flag, the shared error responses, and the request body
schemas (the routes parse bodies by hand, to keep their specific error codes).

The `operationId`s are the stable part of the contract: the CLI's commands and the MCP tools are named after them.
"""

import re
from typing import Any, Final

from fastapi import FastAPI, routing
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from pydantic.json_schema import models_json_schema

from .api_docs import TAGS
from .api_models import REQUEST_EXAMPLES, REQUEST_MODELS, Error
from .db.specs import ID_PATTERN
from .routes.deps import Needs, signed_in

API_VERSION: Final = "1.0.0"

DESCRIPTION: Final = """\
Manage a Showbug account from code: organisations, projects, SDK keys, allowed origins, members, invites,
integrations, deliveries and recorded sessions. Everything the dashboard does is here.

**Authentication.** Send `Authorization: Bearer sbp_...`, an API token an owner or admin created under
Settings, API tokens. A token belongs to one organisation, acts as the user who made it (with that user's
current role, never above admin) and is limited to its scopes. Each operation lists the scope it needs in
`x-required-scope` and in its `security`. A scope with `:write` also allows `:read`. A few operations are for a
signed-in person only (`x-session-only`): making a token, deleting a project.

**Errors.** Every failure is `{"error": {"code": "...", "message": "..."}}`. Branch on `code`. When a
parameter was wrong the error also names it (`field`) and what it may be (`allowed`: a list, or a range like
`{"min": 1, "max": 200}`); when a token lacks a scope it names it (`requiredScope`). The message never repeats
what you sent.

**Pagination.** Lists that grow take `limit` and `cursor` and answer `nextCursor` (null on the last page).
A session is large: `listSessions` takes `view=summary` or `fields` to send only what you need.

**Retries.** Creates accept an `Idempotency-Key` header. The same key and request return the first answer
(`Idempotent-Replayed: true`); a different request with the same key is `422 idempotency_key_reused`.

**Rate limits.** Each token may make 120 requests per minute. Every answer carries `RateLimit-Limit`,
`RateLimit-Remaining` and `RateLimit-Reset`; over the limit is `429 rate_limited` with `Retry-After`.
"""

_SERVERS: Final = [
    {"url": "https://api.showbugai.com", "description": "Production"},
    {"url": "https://preprod-api.showbugai.com", "description": "Pre-production"},
    {"url": "https://dev-api.showbugai.com", "description": "Development"},
    {"url": "http://localhost:8000", "description": "Local development (`bun run dev:api`)"},
]

# status -> (code, why, what else the error carries)
_ERROR_EXAMPLES: Final[dict[str, tuple[str, str, dict[str, Any]]]] = {
    "401": ("unauthenticated", "Missing, invalid, expired or revoked credentials.", {}),
    "403": (
        "insufficient_scope",
        "The token lacks a scope (`requiredScope` says which), or the role is too low.",
        {"requiredScope": "projects:write"},
    ),
    "404": ("not_found", "No such thing, or it belongs to someone else.", {}),
    "409": ("conflict", "The request conflicts with the current state.", {}),
    "422": (
        "invalid",
        "A value is not acceptable: `field` names it and `allowed` says what it may be.",
        {"field": "status", "allowed": ["active", "ended", "abandoned"]},
    ),
    "429": ("rate_limited", "Too many requests: wait for Retry-After.", {}),
}

# What an agent should know about an operation that its route cannot say, by operation id.
# tests/test_openapi.py holds each name to an operation that exists.
_OPEN_WORLD: Final = frozenset(  # it calls Linear, GitHub, a webhook or a customer's page
    {
        "testIntegration",
        "testConnection",
        "listConnectionOptions",
        "connectLinearApiKey",
        "connectGithubToken",
        "disconnectConnection",
        "retryDelivery",
        "retrySessionTickets",
        "verifyInstall",
    }
)
_READ_ONLY_POSTS: Final = frozenset({"verifyInstall"})  # a POST that changes nothing
# The answer holds a secret that is never shown again (a replay of the request omits it).
_SECRET_ONCE: Final = frozenset(
    {"createWebhook", "rotateWebhookSecret", "createInvite", "resendInvite"}
)
_MCP_DEFAULTS: Final = {
    "listSessions": {"view": "summary"}
}  # filled in when an agent leaves them out
# Responses whose items `fields` can trim: schema -> (its list, the item schema, the schema with only `id` required).
_TRIMMED: Final = {"Sessions": ("sessions", "Session", "SessionItem")}

# Path parameters that are ids: what each is and where to get one (a pattern alone leaves an agent guessing).
_IDS: Final = {
    "org_id": (
        "The organisation's id (`org_...`), from `getMe`. The MCP tools fill it in.",
        "org_0123456789abcdef",
    ),
    "project_id": ("The project's id (`prj_...`), from `listProjects`.", "prj_0123456789abcdef"),
    "key_id": ("An SDK key's id (`key_...`), from `listProjectKeys`.", "key_0123456789abcdef"),
    "user_id": ("A member's user id (`usr_...`), from `listMembers`.", "usr_0123456789abcdef"),
    "invite_id": ("An invite's id (`inv_...`), from `listInvites`.", "inv_0123456789abcdef"),
    "token_id": ("An API token's id (`tok_...`), from `listApiTokens`.", "tok_0123456789abcdef"),
    "session_id": ("A session's id (`ses_...`), from `listSessions`.", "ses_0123456789abcdef"),
    "destination_id": (
        "An integration's id (`dst_...`), from `listIntegrations`.",
        "dst_0123456789abcdef",
    ),
    "delivery_id": ("A delivery's id (`dlv_...`), from `listDeliveries`.", "dlv_0123456789abcdef"),
    "connection_id": (
        "A connection's id (`con_...`), from `listConnections`.",
        "con_0123456789abcdef",
    ),
    "view_id": ("A saved view's id (`viw_...`), from `listSavedViews`.", "viw_0123456789abcdef"),
}


def management_routes(app: FastAPI) -> list[Any]:
    """
    The routes that are part of the machine API: the ones that declare an `operation_id` (`api_docs.op`).
    Newer FastAPI keeps included routers lazy, so they are listed through `iter_route_contexts`; older
    versions already flatten them into `app.routes`.
    """
    listed = getattr(routing, "iter_route_contexts", None)
    routes = listed(app.routes) if listed else app.routes
    return [
        route
        for route in routes
        if getattr(route, "operation_id", None) and getattr(route, "include_in_schema", False)
    ]


def _calls(route: Any) -> list[Any]:
    """Every dependency a route resolves, however deep."""
    found: list[Any] = []
    stack = list(route.dependant.dependencies)
    while stack:
        dependency = stack.pop()
        found.append(dependency.call)
        stack.extend(dependency.dependencies)
    return found


def _needs(route: Any) -> Needs | None:
    """The access a route declared, found among the dependencies FastAPI resolved for it."""
    return next((call for call in _calls(route) if isinstance(call, Needs)), None)


def _session_only(route: Any) -> bool:
    """A signed-in person, never an API token: no scope declared, or the signed-in guard itself."""
    needs = _needs(route)
    return (needs is not None and needs.scope is None) or signed_in in _calls(route)


def _error_response(status: str) -> dict[str, Any]:
    code, why, more = _ERROR_EXAMPLES[status]
    return {
        "description": why,
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/Error"},
                "example": {"error": {"code": code, "message": why, **more}},
            }
        },
    }


def build(app: FastAPI) -> dict[str, Any]:
    routes = management_routes(app)
    schema = get_openapi(
        title="Showbug API",
        version=API_VERSION,
        openapi_version="3.1.0",
        summary="Manage a Showbug account from code, a CLI or an AI agent.",
        description=DESCRIPTION,
        routes=routes,
        tags=TAGS,
        servers=_SERVERS,
    )
    components = schema.setdefault("components", {})
    schemas = components.setdefault("schemas", {})
    _, defs = models_json_schema(
        [(model, "validation") for model in REQUEST_MODELS] + [(Error, "serialization")],
        ref_template="#/components/schemas/{model}",
    )
    schemas.update(defs.get("$defs", {}))
    components["securitySchemes"] = {
        "bearerAuth": {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "sbp_ API token",
            "description": "An API token (`sbp_` and 43 characters) from Settings, API tokens. An "
            "operation's `security` lists the scope it needs.",
        },
        "sessionAuth": {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "dbt_ dashboard token",
            "description": "A signed-in person's dashboard token, which every operation accepts and the few "
            "`x-session-only` ones require. Agents use an API token.",
        },
    }
    schema["security"] = [{"bearerAuth": []}, {"sessionAuth": []}]

    by_id = {route.operation_id: route for route in routes}
    for path_item in schema["paths"].values():
        for method, operation in path_item.items():
            route = by_id[operation["operationId"]]
            needs = _needs(route)
            operation["x-required-role"] = needs.role if needs else None
            operation["x-required-scope"] = needs.scope if needs else None  # null: any credential
            if _session_only(route):
                operation["x-session-only"] = True
            if method == "delete" or operation.get("x-destructive"):
                operation["x-destructive"] = True
            _document_agent_facts(operation)
            _document_errors(method, operation)
    # FastAPI documents its own validation error; this API answers every failure in the `Error` shape.
    for name in ("HTTPValidationError", "ValidationError"):
        schemas.pop(name, None)
    for listing, (items, shown, partial) in _TRIMMED.items():
        if listing in schemas and shown in schemas:
            schemas[partial] = {
                **schemas[shown],
                "required": ["id"],
                "description": "A session. With `fields` or `view=summary` only those fields are present; "
                "`id` always is.",
            }
            schemas[listing]["properties"][items]["items"] = {
                "$ref": f"#/components/schemas/{partial}"
            }
    return schema


def _document_agent_facts(operation: dict[str, Any]) -> None:
    """What an agent should know and the route cannot say: security, an example body, what each id is."""
    scope = operation["x-required-scope"]
    operation["security"] = (
        [{"sessionAuth": []}]
        if operation.get("x-session-only")
        else [{"bearerAuth": [scope] if scope else []}, {"sessionAuth": []}]
    )
    operation_id = operation["operationId"]
    if operation_id in _OPEN_WORLD:
        operation["x-open-world"] = True
    if operation_id in _READ_ONLY_POSTS:
        operation["x-read-only"] = True
    if operation_id in _SECRET_ONCE:
        operation["x-secret-once"] = True
    if operation_id in _MCP_DEFAULTS:
        operation["x-mcp-defaults"] = _MCP_DEFAULTS[operation_id]
    media = operation.get("requestBody", {}).get("content", {}).get("application/json")
    if media is not None:
        model = media.get("schema", {}).get("$ref", "").rsplit("/", 1)[-1]
        if model in REQUEST_EXAMPLES:
            media["example"] = REQUEST_EXAMPLES[model]
    for param in operation.get("parameters", []):
        if param["in"] == "path" and param["name"] in _IDS:
            what, example = _IDS[param["name"]]
            param["description"] = what
            param["schema"] = {
                **param.get("schema", {}),
                "pattern": ID_PATTERN,
                "examples": [example],
            }


def _document_errors(method: str, operation: dict[str, Any]) -> None:
    """The failures an operation can answer with, all in the one `Error` shape."""
    takes_input = "requestBody" in operation or any(
        p["in"] == "query" for p in operation.get("parameters", [])
    )
    responses = operation.setdefault("responses", {})
    responses.pop("422", None)  # FastAPI's version describes a different body
    for status in _ERROR_EXAMPLES:
        if status == "422" and not takes_input:
            continue
        if status == "409" and method == "get":
            continue
        responses.setdefault(status, _error_response(status))


def install_openapi(app: FastAPI) -> None:
    """Serve the document and make `app.openapi()` return it (the MCP tool list reads it too)."""

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = build(app)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]

    @app.get("/api/v1/openapi.json", include_in_schema=False)
    async def document() -> JSONResponse:
        # Public and the same for everyone, so it may be cached and read from any page.
        return JSONResponse(
            app.openapi(),
            headers={"Cache-Control": "public, max-age=300", "Access-Control-Allow-Origin": "*"},
        )


def operation_name(operation_id: str) -> str:
    """`listProjects` -> `list_projects`: how the CLI and MCP name an operation."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", operation_id).lower()
