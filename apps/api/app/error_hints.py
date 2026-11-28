"""
What an agent needs to fix a request one of our checks refused: which parameter was wrong, and what it may be
(`field` and `allowed` in the error body, app/api_errors.py).

Two sources. `HINTS` is by error code, for the checks the routes make by hand (a role, a scope, an origin).
`describe_validation` is for the framework's own checks of query and path parameters: it reads the limits off the
operation's schema in the OpenAPI document, so the answer cannot disagree with what is documented. Both name only
our parameters and our limits, never anything the client sent.
"""

from collections.abc import Sequence
from typing import Any, Final

from fastapi import FastAPI, Request

from .config import MAX_RETENTION_DAYS, MIN_RETENTION_DAYS
from .tenancy.limits import CEILINGS, FLOORS, LIMIT_KEYS, MAX_ALLOWED_ORIGINS, MAX_ORIGIN_LENGTH
from .tenancy.scopes import SCOPES

# Kept equal to `tenancy.dashboard_auth.ROLES` and `integrations.webhook.EVENTS` by tests/test_error_hints.py
# (importing them here would loop: the app state imports the error handlers).
_ROLES: Final = ["viewer", "member", "admin", "owner"]
_EVENTS: Final = ["session.completed", "ticket.created"]

# code -> (the parameter, what it may be or None). A raise site that knows better says so itself.
HINTS: Final[dict[str, tuple[str, Any]]] = {
    "invalid_role": ("role", _ROLES),
    "invalid_scopes": ("scopes", sorted(SCOPES)),
    "invalid_expiry": ("expiresInDays", {"min": 1, "max": 365}),
    "invalid_retention": ("days", {"min": MIN_RETENTION_DAYS, "max": MAX_RETENTION_DAYS}),
    "invalid_limits": (
        "limits",
        {
            name: {"min": getattr(FLOORS, name), "max": getattr(CEILINGS, name)}
            for name in LIMIT_KEYS
        },
    ),
    "invalid_origins": (
        "allowedOrigins",
        {
            "format": "scheme://host[:port], no path",
            "maxItems": MAX_ALLOWED_ORIGINS,
            "maxLength": MAX_ORIGIN_LENGTH,
        },
    ),
    "invalid_name": ("name", {"maxLength": 120}),
    "invalid_label": ("label", {"maxLength": 80}),
    # The keys of a saved view's filter: kept equal to `tenancy.views.FILTER_KEYS` by tests/test_saved_views.py.
    "invalid_view": (
        "filter",
        ["project", "status", "triage", "assignee", "priority", "range", "q", "order"],
    ),
    "invalid_view_name": ("name", {"minLength": 1, "maxLength": 60}),
    "invalid_email": ("email", {"format": "name@example.com"}),
    "invalid_project": ("project", None),
    "invalid_triage": ("triage", ["new", "triaged", "in_progress", "resolved", "ignored"]),
    "invalid_assignee": ("assigneeId", None),
    "invalid_priority": ("priority", ["urgent", "high", "medium", "low"]),
    "invalid_ids": ("ids", {"minItems": 1, "maxItems": 100}),
    "invalid_events": ("events", _EVENTS),
    "invalid_kind": ("kind", ["linear", "github"]),
    "invalid_repo": ("repo", {"format": "owner/name"}),
    "invalid_destination": ("destinationId", None),
    "invalid_issue_title": ("title", {"minLength": 1, "maxLength": 200}),
    "invalid_issue_body": ("body", {"minLength": 1, "maxLength": 20000}),
    "invalid_status": ("status", None),
    "invalid_cursor": ("cursor", None),
    "invalid_url": ("url", {"format": "http or https URL with a host"}),
    "invalid_idempotency_key": (
        "Idempotency-Key",
        {"minLength": 1, "maxLength": 128, "characters": "A-Z a-z 0-9 . _ : -"},
    ),
    "invalid_api_key": ("apiKey", None),
    "invalid_token": ("token", None),
    "confirmation_mismatch": ("confirm", None),
}


def hint_for(code: str) -> tuple[str | None, Any]:
    """The default `(field, allowed)` for an error code, or `(None, None)`."""
    return HINTS.get(code, (None, None))


# --- the framework's own validation ------------------------------------------------------------------------

_WHERE = {"query", "path", "header"}


def _operation(app: FastAPI, operation_id: str) -> dict[str, Any] | None:
    for item in app.openapi().get("paths", {}).values():
        for operation in item.values():
            if isinstance(operation, dict) and operation.get("operationId") == operation_id:
                return operation
    return None


def _schema(request: Request, where: str, name: str) -> dict[str, Any]:
    """The documented schema of the parameter that failed, or {} when there is none to read."""
    operation_id = getattr(request.scope.get("route"), "operation_id", None)
    if not operation_id:
        return {}
    try:
        operation = _operation(request.app, operation_id) or {}
    except Exception:  # a hint must never turn a 422 into a 500
        return {}
    for param in operation.get("parameters", []):
        if param.get("in") == where and param.get("name", "").lower() == name.lower():
            return param.get("schema") or {}
    return {}


def _flat(schema: dict[str, Any]) -> dict[str, Any]:
    """`Optional[X]` is `anyOf: [X, null]`: the limits are in the branch that is not null."""
    for branch in schema.get("anyOf", []):
        if branch.get("type") != "null":
            return {**schema, **branch}
    return schema


def _allowed(schema: dict[str, Any]) -> Any:
    schema = _flat(schema)
    if "enum" in schema:
        return list(schema["enum"])
    if "minimum" in schema or "maximum" in schema:
        return {k: schema[v] for k, v in (("min", "minimum"), ("max", "maximum")) if v in schema}
    if "maxLength" in schema or "minLength" in schema:
        return {k: schema[k] for k in ("minLength", "maxLength") if k in schema}
    if schema.get("format") == "date-time":
        return {"format": "ISO 8601 date-time, like 2026-11-29T10:00:00Z"}
    return None


def _sentence(field: str, kind: str, allowed: Any) -> str:
    name = f"`{field}`"
    if kind == "missing":
        return f"{name} is required."
    if isinstance(allowed, list):
        return f"{name} must be one of: {', '.join(map(str, allowed))}."
    if isinstance(allowed, dict) and ("min" in allowed or "max" in allowed):
        low, high = allowed.get("min"), allowed.get("max")
        span = (
            f"from {low} to {high}"
            if low is not None and high is not None
            else f"at least {low}"
            if low is not None
            else f"at most {high}"
        )
        return f"{name} must be a whole number {span}."
    if isinstance(allowed, dict) and "maxLength" in allowed:
        return f"{name} must be at most {allowed['maxLength']} characters."
    if isinstance(allowed, dict) and "format" in allowed:
        return f"{name} must be an {allowed['format']}."
    if kind.startswith("bool"):
        return f"{name} must be true or false."
    if kind.startswith("int"):
        return f"{name} must be a whole number."
    return f"{name} is not valid."


def describe_validation(
    request: Request, problems: Sequence[Any]
) -> tuple[str | None, Any, str | None]:
    """`(field, allowed, message)` for the first problem with a query, path or header parameter, else Nones."""
    for problem in problems:
        loc: Sequence[Any] = problem.get("loc") or ()
        if len(loc) < 2 or loc[0] not in _WHERE:
            continue
        field = str(loc[-1])
        allowed = _allowed(_schema(request, str(loc[0]), field))
        return field, allowed, _sentence(field, str(problem.get("type", "")), allowed)
    return None, None, None
