"""
One logging setup for the API and the worker: a JSON object per line on stdout.

A line holds a message (or the fields of a JSON message, which is how the worker has always logged), the ids
bound to the request or job in progress (`request_id`, `org`, `project`, `session`, `job`), and for an
exception its traceback. Never a header, a query string, a body or a client address: the request line names
the route template, not the path, and credentials in a URL, a bearer token or a provider key are masked in
every line. Ids are opaque and are bound only when they have the shape of one, so a request cannot put
anything else in a log.
"""

import contextlib
import contextvars
import json
import logging
import os
import re
import sys
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

access = logging.getLogger("showbug.access")

_ID: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_REQUEST_ID: Final = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
# user:password@ in a URL, a bearer token, a provider key, and our own token prefixes (docs/tenancy.md).
_SECRET: Final = re.compile(
    r"(?<=://)[^/@\s\"]+@|\b(?:Bearer\s+|sk-|(?:dbt|sbp|sst|ivt)_)[A-Za-z0-9._~+/=-]{8,}"
)
# Health checks fire every few seconds; only their failures are worth a line.
_QUIET: Final = frozenset({"/healthz", "/readyz"})
# Libraries that log every URL they call at INFO: a customer's webhook URL can hold its own secret.
_LIBRARIES: Final = (
    "httpx",
    "httpcore",
    "botocore",
    "boto3",
    "urllib3",
    "asyncio",
    "uvicorn.access",
)

_fields: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar(
    "log_fields", default=None
)


def bind(**ids: str | None) -> None:
    """Adds ids to every line of the request or job in progress. A value that is not an id is dropped."""
    current = _fields.get()
    if current is not None:
        current.update({k: v for k, v in ids.items() if isinstance(v, str) and _ID.match(v)})


@contextlib.contextmanager
def context(**ids: str | None) -> Iterator[None]:
    """The same for a block of work that is not a request, such as one job of the worker."""
    token = _fields.set({})
    try:
        bind(**ids)
        yield
    finally:
        _fields.reset(token)


def _mask(text: str) -> str:
    return _SECRET.sub(lambda m: "***@" if m.group().endswith("@") else "***", text)


class JsonFormatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds")

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        try:
            fields = json.loads(message)
        except ValueError:
            fields = None
        if not isinstance(fields, dict):
            fields = {"msg": message}
        line = {
            "ts": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            **(_fields.get() or {}),
        }
        if record.exc_info:
            line["exc"] = self.formatException(record.exc_info)
        return _mask(json.dumps({**line, **fields}, default=str))


def configure() -> None:
    """
    Idempotent. The root logger gets one JSON handler on stdout; `LOG_LEVEL` (default INFO) sets its level.
    uvicorn sets up its own loggers before it imports the app, so they are pointed at the root one here.
    """
    root = logging.getLogger()
    if not any(getattr(h, "showbug", False) for h in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler.showbug = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    root.setLevel((os.environ.get("LOG_LEVEL") or "INFO").upper())
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    for name in _LIBRARIES:
        logging.getLogger(name).setLevel(logging.WARNING)


class RequestLog:
    """
    Pure ASGI middleware: one line per request with its method, route template, status and latency in ms,
    and the `X-Request-Id` the caller sent (when it has the shape of one) or a new one, returned in the answer.
    A streamed answer is timed to its last byte.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        given = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"x-request-id"), "")
        request_id = given if _REQUEST_ID.match(given) else uuid.uuid4().hex[:16]
        token = _fields.set({"request_id": request_id})
        status, started = 500, time.perf_counter()

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = [*message.get("headers", ()), (b"x-request-id", request_id.encode())]
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            self._emit(scope, status, (time.perf_counter() - started) * 1000)
            _fields.reset(token)

    @staticmethod
    def _emit(scope: Scope, status: int, ms: float) -> None:
        if scope["path"] in _QUIET and status < 400:
            return
        params = scope.get("path_params") or {}
        bind(
            org=params.get("org_id"),
            project=params.get("project_id"),
            session=params.get("session_id"),
        )
        route: Any = scope.get("route")
        access.log(
            logging.ERROR if status >= 500 else logging.INFO,
            json.dumps(
                {
                    "msg": "request",
                    "method": scope["method"],
                    "route": getattr(route, "path", None),  # None: no route took it (a 404)
                    "status": status,
                    "ms": round(ms, 1),
                }
            ),
        )
