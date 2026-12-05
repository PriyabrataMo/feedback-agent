"""
What a test needs to drive the API over HTTP without a network, a disk or a real provider.

The database is real (the `world` fixture in conftest.py). Everything outside it is a fake that records
what it was asked to do:

    MemoryStorage     object storage in a dict. A presigned URL is a string that says what it allows, and
                      `browser_put` plays the browser's PUT, including S3's rule that the Content-Type
                      header must be the one that was signed.
    ScriptedRealtime  a voice provider that answers like the mock one, or fails when told to.
    RecordingWorker   counts wake-ups instead of making tickets.
    RecordingEmail    keeps the emails it was asked to send, or fails when told to.
    ManualClock       (tenancy_kit) time that only moves when the test moves it.

conftest.py wires them into the `services` fixture. `make_app` and `api_client` turn that into something
to send requests to:

    app = make_app(services, dashboard.router)
    async with api_client(app) as client:
        response = await client.get("/api/v1/me", headers=bearer(world.a.token))
        assert_error(await client.get("/api/v1/me"), 401, "unauthenticated")

Never call `Settings.from_env()` in a test: it loads apps/api/.env, which can hold live credentials.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Any, Literal
from urllib.parse import quote

import httpx
from fastapi import APIRouter, FastAPI
from starlette.datastructures import State
from tenancy_kit import NOW, ManualClock

from app.config import Settings
from app.db import Mongo
from app.mail.sender import Email, EmailSender
from app.realtime import ClientSession, RealtimeCall, RealtimeProvider
from app.realtime.calls import CallReaper
from app.state import Clock, Services, Worker, install, open_services
from app.storage import StorageProvider

# The text a provider failure carries by default. A test that asserts it never reaches a response proves
# the API does not echo what a provider (or the database) said.
PROVIDER_LEAK = "sk-test-do-not-leak"


# --- object storage ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Presigned:
    method: Literal["PUT", "GET"]
    key: str
    url: str
    content_type: str | None  # what a PUT url was signed for; None for GET
    expires_in_sec: int
    content_length: int | None = (
        None  # the exact body length a PUT url was signed for; None for GET
    )


class SignatureMismatch(Exception):
    """What S3 answers with 403 SignatureDoesNotMatch: the request is not the one that was signed."""


class MemoryStorage(StorageProvider):
    """
    Object storage in a dict. It blocks nothing, so it is safe under blockbuster. It also keeps what was
    asked of it: `gets` (whole-object reads) and `reads` (ranged reads), so a test can show that a
    recording was streamed in ranges and never read whole. `piece` is how much a ranged read hands over
    at a time; a test sets it small to see a range come back in several pieces.
    """

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}  # key -> (body, content type)
        self.encodings: dict[str, str] = {}  # key -> Content-Encoding, for what was stored with one
        self.presigned: list[Presigned] = []
        self.gets: list[str] = []
        self.lists: list[str] = []  # the prefixes it was asked to list
        self.reads: list[tuple[str, int, int]] = []
        self.piece = 256 * 1024

    def _sign(
        self,
        method: Literal["PUT", "GET"],
        key: str,
        content_type: str | None,
        ttl: int,
        content_length: int | None = None,
    ) -> str:
        # The counter makes every url unique, so a test can tell a fresh url from a reused one.
        url = f"https://objects.test/{quote(key)}?method={method}&n={len(self.presigned)}"
        self.presigned.append(Presigned(method, key, url, content_type, ttl, content_length))
        return url

    async def presign_put(
        self, key: str, *, content_type: str, content_length: int, expires_in_sec: int
    ) -> str:
        return self._sign("PUT", key, content_type, expires_in_sec, content_length)

    async def presign_get(self, key: str, *, expires_in_sec: int) -> str:
        return self._sign("GET", key, None, expires_in_sec)

    def _signed(self, url: str, method: str) -> Presigned:
        for signed in self.presigned:
            if signed.url == url and signed.method == method:
                return signed
        raise SignatureMismatch(f"not a {method} url this store signed")

    async def browser_put(self, url: str, body: bytes, *, content_type: str) -> None:
        """
        The browser's `PUT url`. The browser sets Content-Length from the body, so a different type, or a
        body of a different length than was signed, fails the way S3 fails it.
        """
        signed = self._signed(url, "PUT")
        if content_type != signed.content_type:
            raise SignatureMismatch(f"signed for {signed.content_type!r}, sent {content_type!r}")
        if len(body) != signed.content_length:
            raise SignatureMismatch(f"signed for {signed.content_length} bytes, sent {len(body)}")
        self.objects[signed.key] = (body, content_type)

    async def browser_get(self, url: str) -> bytes:
        body, _ = self.objects[self._signed(url, "GET").key]
        return body

    async def put_object(self, key: str, body: bytes, content_type: str) -> None:
        self.objects[key] = (body, content_type)

    async def put_file(
        self, key: str, source: IO[bytes], content_type: str, *, content_encoding: str | None = None
    ) -> None:
        def read() -> bytes:  # off the event loop, as the real providers do
            source.seek(0)
            return source.read()

        self.objects[key] = (await asyncio.to_thread(read), content_type)
        if content_encoding:
            self.encodings[key] = content_encoding

    async def get_object(self, key: str) -> bytes | None:
        self.gets.append(key)
        found = self.objects.get(key)
        return None if found is None else found[0]

    # `list_sizes` stays above `list`: below the method `list`, the name no longer means the builtin type.
    async def list_sizes(self, prefix: str) -> list[tuple[str, int]]:
        self.lists.append(prefix)
        return sorted(
            (k, len(body)) for k, (body, _) in self.objects.items() if k.startswith(prefix)
        )

    async def list(self, prefix: str) -> list[str]:
        self.lists.append(prefix)
        return sorted(key for key in self.objects if key.startswith(prefix))

    async def read_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]:
        self.reads.append((key, start, end))
        body = self.objects[key][0]
        for at in range(start, end + 1, self.piece):
            yield body[at : min(at + self.piece, end + 1)]

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


# --- the voice provider -----------------------------------------------------------------------------


class ScriptedRealtime:
    """
    Answers like the mock provider, records every call, and fails on request. `connect` plays the relay's
    provider: it keeps the offers it was given, answers with a call id, and `hang_up` keeps the ids it ended.
    """

    name = "scripted"

    def __init__(self) -> None:
        self.calls: list[str] = []  # the instructions each call was given
        self.offers: list[str] = []  # the SDP offers `connect` accepted
        self.hung_up: list[str] = []  # the call ids `hang_up` ended
        self.call_id: str | None = (
            "rtc_test"  # what `connect` reports; None plays a provider that gives none
        )
        self._failures: list[BaseException] = []
        self._connect_failures: list[BaseException] = []
        self._hang_up_failures: list[BaseException] = []

    def fail_next(
        self,
        error: BaseException | None = None,
        *,
        times: int = 1,
        on: Literal["create", "connect", "hang_up"] = "create",
    ) -> None:
        """Make the next `times` calls raise `error`. The default message carries PROVIDER_LEAK."""
        failure = error or RuntimeError(f"provider refused the request ({PROVIDER_LEAK})")
        queue = {
            "create": self._failures,
            "connect": self._connect_failures,
            "hang_up": self._hang_up_failures,
        }[on]
        queue.extend([failure] * times)

    async def connect(self, *, instructions: str, offer_sdp: str) -> RealtimeCall:
        if self._connect_failures:
            raise self._connect_failures.pop(0)
        self.offers.append(offer_sdp)
        return RealtimeCall(sdp="v=0 scripted answer", call_id=self.call_id)

    async def hang_up(self, call_id: str) -> None:
        if self._hang_up_failures:
            raise self._hang_up_failures.pop(0)
        self.hung_up.append(call_id)

    async def create_client_session(
        self, *, instructions: str, session_id: str = ""
    ) -> ClientSession:
        self.calls.append(instructions)
        if self._failures:
            raise self._failures.pop(0)
        return ClientSession(
            provider="mock",
            model="scripted",
            client_secret=f"rt-secret-{len(self.calls)}",
            expires_at=int(NOW.timestamp()) + 60,
            connect_url="https://realtime.test/calls",
            instructions=instructions,
        )


# --- the ticket worker ------------------------------------------------------------------------------


class RecordingWorker:
    """Implements `app.state.Worker`. Counts what the app asks of it."""

    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.wakes = 0

    async def start(self) -> None:
        self.started += 1

    async def stop(self) -> None:
        self.stopped += 1

    def wake(self) -> None:
        self.wakes += 1


# --- email ------------------------------------------------------------------------------------------


class RecordingEmail:
    """Implements `app.mail.sender.EmailSender`. A message that was refused is not in `sent`."""

    def __init__(self) -> None:
        self.sent: list[Email] = []
        self._failures: list[BaseException] = []

    def fail_next(self, error: BaseException, *, times: int = 1) -> None:
        """Make the next `times` sends raise `error`: an EmailError, or anything else to play a bug."""
        self._failures.extend([error] * times)

    async def send(self, email: Email) -> str:
        if self._failures:
            raise self._failures.pop(0)
        self.sent.append(email)
        return f"msg-{len(self.sent)}"


# --- services, app, client --------------------------------------------------------------------------


def make_settings(data_dir: Path, **over: Any) -> Settings:
    """Settings that read nothing from the environment. The Mongo URI is a placeholder: tests pass the database in."""
    base = Settings(
        data_dir=data_dir,
        environment="test",
        dev_storage_secret="test-storage-secret",
        mongodb_uri="mongodb://placeholder.invalid/",
        mongodb_db="showbug_test_placeholder",
    )
    return replace(base, **over)


@asynccontextmanager
async def services_for(
    mongo: Mongo,
    data_dir: Path,
    *,
    storage: StorageProvider | None = None,
    realtime: RealtimeProvider | None = None,
    worker: Worker | None = None,
    clock: Clock | None = None,
    google: Any = None,
    email: EmailSender | None = None,
    **settings: Any,
) -> AsyncIterator[Services]:
    """
    `Services` built by `open_services`, the function production uses, around an existing connection.
    Keyword arguments beyond the fakes override `Settings` fields (`environment`, `trusted_proxy_hops`, ...).
    """
    async with open_services(
        make_settings(data_dir, **settings),
        mongo=mongo,
        storage=storage or MemoryStorage(),
        realtime=realtime or ScriptedRealtime(),
        worker=(lambda _: worker) if worker is not None else None,
        clock=clock or ManualClock(),
        google=google,
        email=email,
    ) as services:
        yield services


def make_app(services: Services, *routers: APIRouter) -> FastAPI:
    """A bare app with `services` installed (and so the shared error handlers) and the given routers."""
    app = FastAPI()
    install(app, services)
    for router in routers:
        app.include_router(router)
    return app


def make_platform_app(services: Services) -> FastAPI:
    """
    The management API as `create_app` assembles it in platform mode: every control-plane router, the OpenAPI
    document and `/mcp`, plus what those routes read from `app.state`. Integrations calls go to a fake
    provider that always answers 500, so a test that does not mean to reach one finds out.

    A new app's first request makes FastAPI analyse every route, about 30 ms. So the routed app comes from a
    pool: each call in a test gets an app of its own with a fresh `app.state`, and `return_platform_apps`
    (run by conftest.py after every test) puts them back unless the test added routes or middleware.
    """
    app = _platform_pool.pop() if _platform_pool else _route_platform_app()
    _platform_lent.append(app)
    app.state = State()
    app.dependency_overrides.clear()
    install(app, services)
    app.state.settings = services.settings
    app.state.local_storage = services.storage
    app.state.reaper = CallReaper(services.realtime, logging.getLogger("test"))
    app.state.ticket_http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(500))
    )
    return app


_platform_pool: list[FastAPI] = []
_platform_lent: list[FastAPI] = []
_platform_routes = 0


def _route_platform_app() -> FastAPI:
    global _platform_routes
    from app.openapi import install_openapi
    from app.routes import (
        comments,
        dashboard,
        device,
        insights,
        integrations,
        mcp,
        notifications,
        org_sessions,
        tokens,
        usage,
        views,
    )

    app = FastAPI()
    for router in (
        dashboard.router,
        device.router,
        tokens.router,
        org_sessions.router,
        comments.router,
        insights.router,
        usage.router,
        notifications.router,
        integrations.router,
        integrations.connections,
        integrations.public,
        views.router,
        mcp.router,
    ):
        app.include_router(router)
    install_openapi(app)
    _platform_routes = len(app.router.routes)
    return app


def return_platform_apps() -> None:
    while _platform_lent:
        app = _platform_lent.pop()
        if len(app.router.routes) == _platform_routes and not app.user_middleware:
            _platform_pool.append(app)


@asynccontextmanager
async def api_client(
    app: Any, *, raise_app_exceptions: bool = False
) -> AsyncIterator[httpx.AsyncClient]:
    """
    An httpx client wired straight to an ASGI app. It does not run the app's lifespan, which is why
    `state.install` runs when an app is built, not at start-up. With the default, an unhandled exception
    is answered the way a server would (500) instead of being raised into the test.
    """
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


# --- request and response helpers -------------------------------------------------------------------


def bearer(token: str) -> dict[str, str]:
    """The dashboard's credential: what the Next.js server sends on a signed-in user's behalf."""
    return {"Authorization": f"Bearer {token}"}


def sdk_headers(
    public_key: str, *, session_token: str | None = None, origin: str | None = None
) -> dict[str, str]:
    """What the SDK sends: the project's public key, the session's token once there is one, the page's origin."""
    headers = {"X-Public-Key": public_key}
    if session_token is not None:
        headers["X-Session-Token"] = session_token
    if origin is not None:
        headers["Origin"] = origin
    return headers


def assert_error(response: httpx.Response, status: int, code: str) -> None:
    """
    Every failure of the management API is `{"error": {"code", "message"}}` with `Cache-Control: no-store`
    and nothing else: a program branches on `code`, and `message` is a fixed sentence that never echoes input.
    """
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}, body
    assert set(body["error"]) == {"code", "message"}, body
    assert body["error"]["code"] == code, body
    assert isinstance(body["error"]["message"], str) and body["error"]["message"], body
    assert response.headers.get("cache-control") == "no-store"


def assert_flat_error(response: httpx.Response, status: int, code: str) -> None:
    """The widget's data plane answers `{"error": <code>}` (docs/sdk-api.md), `no-store`, nothing else."""
    assert response.status_code == status, response.text
    assert response.json() == {"error": code}
    assert response.headers.get("cache-control") == "no-store"
