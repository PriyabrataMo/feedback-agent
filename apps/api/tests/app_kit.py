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

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import httpx
from fastapi import APIRouter, FastAPI
from tenancy_kit import NOW, ManualClock

from app.config import Settings
from app.db import Mongo
from app.mail.sender import Email, EmailSender
from app.realtime import ClientSession, RealtimeProvider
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


class SignatureMismatch(Exception):
    """What S3 answers with 403 SignatureDoesNotMatch: the request is not the one that was signed."""


class MemoryStorage(StorageProvider):
    """Object storage in a dict. It blocks nothing, so it is safe under blockbuster."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}  # key -> (body, content type)
        self.presigned: list[Presigned] = []

    def _sign(
        self, method: Literal["PUT", "GET"], key: str, content_type: str | None, ttl: int
    ) -> str:
        # The counter makes every url unique, so a test can tell a fresh url from a reused one.
        url = f"https://objects.test/{quote(key)}?method={method}&n={len(self.presigned)}"
        self.presigned.append(Presigned(method, key, url, content_type, ttl))
        return url

    async def presign_put(self, key: str, *, content_type: str, expires_in_sec: int) -> str:
        return self._sign("PUT", key, content_type, expires_in_sec)

    async def presign_get(self, key: str, *, expires_in_sec: int) -> str:
        return self._sign("GET", key, None, expires_in_sec)

    def _signed(self, url: str, method: str) -> Presigned:
        for signed in self.presigned:
            if signed.url == url and signed.method == method:
                return signed
        raise SignatureMismatch(f"not a {method} url this store signed")

    async def browser_put(self, url: str, body: bytes, *, content_type: str) -> None:
        """The browser's `PUT url` with a Content-Type header. A different type than was signed fails."""
        signed = self._signed(url, "PUT")
        if content_type != signed.content_type:
            raise SignatureMismatch(f"signed for {signed.content_type!r}, sent {content_type!r}")
        self.objects[signed.key] = (body, content_type)

    async def browser_get(self, url: str) -> bytes:
        body, _ = self.objects[self._signed(url, "GET").key]
        return body

    async def put_object(self, key: str, body: bytes, content_type: str) -> None:
        self.objects[key] = (body, content_type)

    async def get_object(self, key: str) -> bytes | None:
        found = self.objects.get(key)
        return None if found is None else found[0]

    async def list(self, prefix: str) -> list[str]:
        return sorted(key for key in self.objects if key.startswith(prefix))

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


# --- the voice provider -----------------------------------------------------------------------------


class ScriptedRealtime:
    """Answers like the mock provider, records every call, and fails on request."""

    name = "scripted"

    def __init__(self) -> None:
        self.calls: list[str] = []  # the instructions each call was given
        self._failures: list[BaseException] = []

    def fail_next(self, error: BaseException | None = None, *, times: int = 1) -> None:
        """Make the next `times` calls raise `error`. The default message carries PROVIDER_LEAK."""
        failure = error or RuntimeError(f"provider refused the request ({PROVIDER_LEAK})")
        self._failures.extend([failure] * times)

    async def create_client_session(self, *, instructions: str) -> ClientSession:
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
    """
    from app.openapi import install_openapi
    from app.routes import dashboard, integrations, mcp, org_sessions, tokens

    app = make_app(
        services,
        dashboard.router,
        tokens.router,
        org_sessions.router,
        integrations.router,
        integrations.public,
        mcp.router,
    )
    app.state.settings = services.settings
    app.state.local_storage = services.storage
    app.state.ticket_http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(500))
    )
    install_openapi(app)
    return app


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
