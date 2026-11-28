"""
Answers the application gives on purpose, each with the HTTP status it means.

These are not the data layer's errors (app/db/errors.py). A DbError is a bug or an outage and ends as
a 500 that someone investigates. A DomainError is a normal answer: "no such project", "you may not do
that", "slow down". `code` is the whole body of the response, {"error": code}; it is a stable
snake_case word and never carries a tenant's data, so it is safe to show to any caller.

Missing and foreign look the same on purpose: a row that belongs to another tenant raises NotFound,
exactly as a row that does not exist does, so an id cannot be used to probe who owns what.
"""

from collections.abc import Mapping
from typing import Any


class DomainError(Exception):
    default_status = 400
    default_code = "bad_request"

    def __init__(
        self,
        code: str | None = None,
        *,
        status: int | None = None,
        headers: Mapping[str, str] | None = None,
        field: str | None = None,
        allowed: Any = None,
        required_scope: str | None = None,
        message: str | None = None,
    ):
        self.code = code or self.default_code
        self.status = status or self.default_status
        self.headers: dict[str, str] = dict(headers or {})
        # What an agent needs to correct itself, sent in the error body (app/api_errors.py): the parameter that
        # was wrong, the values or range it may take, the scope a token lacked, and a sentence that names them.
        # Only our own names and limits, never what the client sent.
        self.field = field
        self.allowed = allowed
        self.required_scope = required_scope
        self.message = message
        super().__init__(self.code)


class Unauthenticated(DomainError):
    """No credential, or one that does not verify (unknown, expired, revoked)."""

    default_status = 401
    default_code = "unauthenticated"


class Forbidden(DomainError):
    """The caller is who they say they are and is a member, but their role does not allow this."""

    default_status = 403
    default_code = "forbidden"


class NotFound(DomainError):
    """Absent, or present but owned by someone else. The two are never told apart."""

    default_status = 404
    default_code = "not_found"


class Conflict(DomainError):
    default_status = 409
    default_code = "conflict"


class Invalid(DomainError):
    """The request was understood and its content is not acceptable."""

    default_status = 422
    default_code = "invalid"


class RateLimited(DomainError):
    default_status = 429
    default_code = "rate_limited"

    def __init__(
        self,
        code: str | None = None,
        *,
        retry_after: int | None = None,
        headers: Mapping[str, str] | None = None,
    ):
        wait = {"Retry-After": str(max(1, retry_after))} if retry_after else {}
        super().__init__(code, headers={**(headers or {}), **wait})
        self.retry_after = retry_after
