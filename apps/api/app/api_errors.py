"""
One shape for every failure the API answers with: `{"error": "<code>"}` and the status that code
deserves, whichever layer raised it. Routes raise DomainErrors (app/tenancy/errors.py); the framework
raises its own validation and HTTP errors; the data layer raises DbErrors; anything else is a bug and
answers a bare 500 `internal`.

Nothing the client sent goes back to it (Pydantic's messages quote the offending value), and nothing
from a server-side exception does either: a driver message can carry a host, a query or a document.
What an operator needs is in the logs.

CORS is not done here. The data plane's CORS layer wraps every response, so it also covers these.
"""

import logging
from collections.abc import Mapping
from typing import Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .db import DbError, Unavailable
from .tenancy.errors import DomainError

log = logging.getLogger("app.errors")

# Seconds a client is told to wait when MongoDB cannot answer.
UNAVAILABLE_RETRY_SECONDS: Final = 5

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


def error_response(
    status: int, code: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    """
    The one form an error takes on the wire. Never cached: it may say something about a credential, so
    `Cache-Control` is ours alone and a header handed in cannot replace it.
    """
    extra = {
        name: value for name, value in (headers or {}).items() if name.lower() != "cache-control"
    }
    return JSONResponse(
        {"error": code},
        status_code=status,
        headers={**extra, "Cache-Control": "no-store"},
    )


def internal_error() -> JSONResponse:
    return error_response(500, "internal")


def _framework_code(status: int) -> str:
    if status in _FRAMEWORK_CODES:
        return _FRAMEWORK_CODES[status]
    return "internal" if status >= 500 else f"http_{status}"


def install_error_handlers(app: FastAPI) -> None:
    """Idempotent: installing twice leaves the same handlers in place."""

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return error_response(exc.status, exc.code, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Only the kind of problem is used: the messages and `loc` entries can quote what was sent.
        if any(problem.get("type") == "json_invalid" for problem in exc.errors()):
            return error_response(400, "bad_json")
        return error_response(422, "invalid")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Unknown routes (404) and wrong methods (405, with its `Allow` header) come through here.
        return error_response(exc.status_code, _framework_code(exc.status_code), exc.headers)

    @app.exception_handler(Unavailable)
    async def unavailable(_: Request, exc: Unavailable) -> JSONResponse:
        log.warning("database unavailable", exc_info=exc)
        return error_response(503, "unavailable", {"Retry-After": str(UNAVAILABLE_RETRY_SECONDS)})

    @app.exception_handler(DbError)
    async def database_error(_: Request, exc: DbError) -> JSONResponse:
        # A tenancy or schema violation is a bug in our code, never something a client caused
        # (app/db/errors.py), so it is logged as an error with its traceback.
        log.error("database error", exc_info=exc)
        return internal_error()

    @app.exception_handler(Exception)
    async def unexpected(_: Request, __: Exception) -> JSONResponse:
        # Starlette re-raises after this answers, so the server logs the traceback itself.
        return internal_error()
