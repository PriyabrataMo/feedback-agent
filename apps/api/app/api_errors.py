"""
One shape for every failure the management API answers with:

    {"error": {"code": "<snake_case>", "message": "<a safe sentence>"}}

and the status that code deserves, whichever layer raised it. Routes raise DomainErrors
(app/tenancy/errors.py); the framework raises its own validation and HTTP errors; the data layer raises
DbErrors; anything else is a bug and answers a bare 500 `internal`. `code` is what a program branches on;
`message` (app/error_messages.py) is for whoever reads the log.

The widget's data plane (`/api/v1/sessions`, `/api/v1/storage`) keeps the shape its SDK and docs/sdk-api.md were
written against, `{"error": "<code>"}`. It is a different API with a different reader.

Nothing the client sent goes back to it (Pydantic's messages quote the offending value), and nothing
from a server-side exception does either: a driver message can carry a host, a query or a document.
What an operator needs is in the logs.

CORS is not done here. The data plane's CORS layer wraps every response, so it also covers these.
"""

import logging
from collections.abc import Mapping
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .db import DbError, Unavailable
from .error_hints import describe_validation, hint_for
from .error_messages import message_for
from .tenancy.errors import DomainError

log = logging.getLogger("app.errors")

# Seconds a client is told to wait when MongoDB cannot answer.
UNAVAILABLE_RETRY_SECONDS: Final = 5

# The widget's endpoints, which answer in the older, flat shape.
DATA_PLANE_PREFIXES: Final = ("/api/v1/sessions", "/api/v1/storage")

# What the framework's own HTTP errors are called on the wire. Anything else is `http_<status>`.
_FRAMEWORK_CODES: Final = {
    400: "bad_request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "too_large",
    415: "unsupported_media_type",
    422: "invalid",
    429: "rate_limited",
    503: "unavailable",
}


def error_body(
    status: int,
    code: str,
    *,
    message: str | None = None,
    field: str | None = None,
    allowed: Any = None,
    required_scope: str | None = None,
) -> dict[str, Any]:
    """
    `{"error": {"code", "message"}}`, plus what the caller needs to correct itself when there is one: `field` (the
    parameter that was wrong), `allowed` (the values or range it may take) and `requiredScope` (what a token lacked).
    A key with nothing to say is left out. Only our own names and limits go in, never what the client sent.
    """
    error: dict[str, Any] = {"code": code, "message": message or message_for(code, status)}
    if field is not None:
        error["field"] = field
    if allowed is not None:
        error["allowed"] = allowed
    if required_scope is not None:
        error["requiredScope"] = required_scope
    return {"error": error}


def error_response(
    status: int,
    code: str,
    headers: Mapping[str, str] | None = None,
    *,
    flat: bool = False,
    message: str | None = None,
    field: str | None = None,
    allowed: Any = None,
    required_scope: str | None = None,
) -> JSONResponse:
    """
    The one form an error takes on the wire (`flat` is the data plane's `{"error": code}`). Never cached: it
    may say something about a credential, so `Cache-Control` is ours alone and a header handed in cannot
    replace it.
    """
    extra = {
        name: value for name, value in (headers or {}).items() if name.lower() != "cache-control"
    }
    body = (
        {"error": code}
        if flat
        else error_body(
            status,
            code,
            message=message,
            field=field,
            allowed=allowed,
            required_scope=required_scope,
        )
    )
    return JSONResponse(body, status_code=status, headers={**extra, "Cache-Control": "no-store"})


def _flat(request: Request) -> bool:
    return request.url.path.startswith(DATA_PLANE_PREFIXES)


def internal_error(request: Request) -> JSONResponse:
    return error_response(500, "internal", flat=_flat(request))


def _framework_code(status: int) -> str:
    if status in _FRAMEWORK_CODES:
        return _FRAMEWORK_CODES[status]
    return "internal" if status >= 500 else f"http_{status}"


def install_error_handlers(app: FastAPI) -> None:
    """Idempotent: installing twice leaves the same handlers in place."""

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> JSONResponse:
        # What a raise site says wins; the code's own hint fills in the rest (its `allowed` only for its own field).
        hint_field, hint_allowed = hint_for(exc.code)
        field = exc.field or hint_field
        allowed = exc.allowed if exc.allowed is not None else (hint_allowed if field == hint_field else None)
        return error_response(
            exc.status,
            exc.code,
            exc.headers,
            flat=_flat(request),
            message=exc.message,
            field=field,
            allowed=allowed,
            required_scope=exc.required_scope,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        problems = exc.errors()
        if any(problem.get("type") == "json_invalid" for problem in problems):
            return error_response(400, "bad_json", flat=_flat(request))
        # Only our own parameter names and limits go back (error_hints.py): the framework's messages and its
        # `input` can quote what was sent, so they are never used.
        field, allowed, message = describe_validation(request, problems)
        return error_response(
            422, "invalid", flat=_flat(request), message=message, field=field, allowed=allowed
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Unknown routes (404) and wrong methods (405, with its `Allow` header) come through here.
        return error_response(
            exc.status_code, _framework_code(exc.status_code), exc.headers, flat=_flat(request)
        )

    @app.exception_handler(Unavailable)
    async def unavailable(request: Request, exc: Unavailable) -> JSONResponse:
        log.warning("database unavailable", exc_info=exc)
        return error_response(
            503, "unavailable", {"Retry-After": str(UNAVAILABLE_RETRY_SECONDS)}, flat=_flat(request)
        )

    @app.exception_handler(DbError)
    async def database_error(request: Request, exc: DbError) -> JSONResponse:
        # A tenancy or schema violation is a bug in our code, never something a client caused
        # (app/db/errors.py), so it is logged as an error with its traceback.
        log.error("database error", exc_info=exc)
        return internal_error(request)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, __: Exception) -> JSONResponse:
        # Starlette re-raises after this answers, so the server logs the traceback itself.
        return internal_error(request)
