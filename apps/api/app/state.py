"""
What one running API instance holds, and how the routes, the worker and the operator CLI reach it.

`Services` is the whole set, built once by `open_services` and passed around explicitly: a route takes
it as a dependency (`ServicesDep`), a test builds one around a throwaway database, the CLI opens one
without starting a web server. Nothing else in the application reads settings or opens a connection on
its own, so what a test builds is what runs in production.

`settings_problems` is the start-up checklist. Its output reaches logs and terminals, so it names
environment variables and never their values.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Annotated, Final, Protocol, cast

import httpx
from fastapi import Depends, FastAPI, Request

from .api_errors import install_error_handlers
from .config import Settings
from .db import Mongo
from .mail.sender import EmailSender, LogSender, build_sender
from .ratelimit import RateLimiter
from .realtime import RealtimeProvider
from .realtime.mock import MockProvider
from .realtime.openai import OpenAIProvider
from .storage import LocalStorage, S3Storage, StorageProvider
from .tenancy.google import GoogleVerifier, JwksGoogleVerifier
from .tenancy.passwords import PasswordHasher
from .tenancy.secretbox import SecretBox

# The landing page's waitlist lives here in production (WAITLIST_DB; app/db/waitlist.py). Tenant data is
# never created next to a public form's. infra/mongo/gen_roles.py reads this line.
WAITLIST_DATABASE = "showbug"
# Sign-ups one visitor may make a minute (app/routes/waitlist.py).
WAITLIST_RATE_PER_MINUTE: Final = 5
# The browser sign-in for machines (app/routes/device.py): codes one address may start a minute, and the polls and
# lookups one address (a terminal) or one signed-in person (the approval page) may make. A terminal polls every
# 5 seconds, so the second is generous: it only stops a flood.
DEVICE_START_PER_MINUTE: Final = 10
DEVICE_POLL_PER_MINUTE: Final = 120
# Reading a shared session by its link (app/routes/share.py): requests one client address may make a minute. A page
# fetches the view, the replay and the video in ranges (a player seeks), so it is generous; it only stops a flood.
SHARE_PER_MINUTE: Final = 240


class ConfigError(RuntimeError):
    """The deployment is not set up to run. `problems` name environment variables, never values."""

    def __init__(self, problems: Sequence[str]):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


class Clock(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware (UTC)."""
        ...


class SystemClock:
    def now(self) -> datetime:
        # Whole milliseconds, which is all MongoDB keeps: what a create answers is then exactly what a later
        # read of the same row says (it used to differ in the last three digits).
        now = datetime.now(UTC)
        return now.replace(microsecond=now.microsecond // 1000 * 1000)


class Worker(Protocol):
    """The background loop that turns ended sessions into tickets (app/worker)."""

    async def start(self) -> None: ...

    async def stop(self) -> None:
        """Idempotent, and safe to call on a worker that was never started."""
        ...

    def wake(self) -> None:
        """A session just became ready for a ticket: look now instead of at the next poll."""
        ...


class NullWorker:
    """Does nothing. For the CLI, and for tests that are not about tickets."""

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    def wake(self) -> None:
        return None


@dataclass(frozen=True, slots=True)
class Services:
    settings: Settings
    mongo: Mongo
    secrets: SecretBox
    hasher: PasswordHasher
    storage: StorageProvider
    realtime: RealtimeProvider
    worker: Worker
    clock: Clock = field(default_factory=SystemClock)
    # None when GOOGLE_CLIENT_ID is not set: Google sign-in then answers 503 `google_not_configured`.
    google: GoogleVerifier | None = None
    # Outbound email (app/mail). `open_services` picks the provider from the settings.
    email: EmailSender = field(default_factory=LogSender)
    # One bucket per API token (app/ratelimit.py). `open_services` sizes it from the settings.
    token_limiter: RateLimiter = field(default_factory=lambda: RateLimiter(120))
    # One bucket per visitor of the public waitlist form, keyed by a hash of the IP (app/routes/waitlist.py).
    waitlist_limiter: RateLimiter = field(
        default_factory=lambda: RateLimiter(WAITLIST_RATE_PER_MINUTE)
    )
    # Starting a device-code sign-in (per address) and polling or looking one up (per address or person).
    device_start_limiter: RateLimiter = field(
        default_factory=lambda: RateLimiter(DEVICE_START_PER_MINUTE)
    )
    device_poll_limiter: RateLimiter = field(
        default_factory=lambda: RateLimiter(DEVICE_POLL_PER_MINUTE)
    )
    # The public page a share link opens, per client address.
    share_limiter: RateLimiter = field(default_factory=lambda: RateLimiter(SHARE_PER_MINUTE))


type WorkerFactory = Callable[[Services], Worker]


# --- reaching the services from a route ---------------------------------------------------------------


def install(app: FastAPI, services: Services) -> None:
    """Make `services` the app's, and answer every failure in the API's one error shape."""
    app.state.services = services
    install_error_handlers(app)


def get_services(request: Request) -> Services:
    services = getattr(request.app.state, "services", None)
    if not isinstance(services, Services):
        raise RuntimeError("this app has no services: call state.install(app, services)")
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


# --- start-up ---------------------------------------------------------------------------------------


def _missing(value: str | None) -> bool:
    return value is None or not value.strip()


def settings_problems(settings: Settings) -> list[str]:
    """
    Everything that stops these settings from running, by environment-variable name. Production (anything
    but APP_ENV development or test) additionally needs the pieces a pilot's data depends on: a key to
    seal secrets, object storage that outlives the machine, and the real voice provider.
    """
    problems: list[str] = []
    if _missing(settings.mongodb_uri):
        problems.append("MONGODB_URI is not set")
    if _missing(settings.mongodb_db):
        problems.append("MONGODB_DB is not set")
    elif settings.mongodb_db.lower() == WAITLIST_DATABASE:
        # Compared without regard to case because MongoDB refuses two database names that differ only
        # by case, so "Showbug" would fail at its first write with a far less helpful message.
        problems.append(f"MONGODB_DB must not be {WAITLIST_DATABASE!r}: the waitlist's database")
    elif (
        waitlist_db := (settings.waitlist_db or "").strip().lower()
    ) == settings.mongodb_db.lower():
        problems.append(
            f"MONGODB_DB must not be WAITLIST_DB ({waitlist_db!r}): it is the waitlist's"
        )
    backend = settings.storage_backend
    if backend not in ("local", "s3"):
        problems.append("STORAGE_BACKEND must be 'local' or 's3'")
    elif backend == "s3":
        if _missing(settings.s3.bucket):
            problems.append("S3_BUCKET is not set")
        if settings.is_production and _missing(settings.s3.region):
            problems.append("S3_REGION is not set")
    elif settings.is_production:
        problems.append("STORAGE_BACKEND must be 's3' in production")
    if settings.email_provider not in ("ses", "log"):
        problems.append("EMAIL_PROVIDER must be 'ses' or 'log'")
    if settings.is_production:
        if _missing(settings.secrets_key):
            problems.append("SECRETS_KEY is not set")
        if _missing(settings.openai_api_key):
            problems.append("OPENAI_API_KEY is not set")
        if _missing(settings.google_client_id) and not settings.demo_login_enabled:
            problems.append("GOOGLE_CLIENT_ID is not set")
    return problems


def build_storage(settings: Settings) -> StorageProvider:
    """
    Our bucket or the dev disk. Blocking (boto3 reads its service models from disk), so callers on the
    event loop run it through `asyncio.to_thread`.
    """
    s3 = settings.s3
    if settings.storage_backend == "s3" and s3.bucket:
        return S3Storage.managed(
            s3.bucket, region=s3.region, endpoint_url=s3.endpoint_url, key_prefix=s3.key_prefix
        )
    if settings.storage_backend == "local":
        return LocalStorage(settings.data_dir / "objects", settings.dev_storage_secret)
    raise ConfigError(["STORAGE_BACKEND and S3_BUCKET do not describe a usable store"])


@asynccontextmanager
async def open_services(
    settings: Settings,
    *,
    mongo: Mongo | None = None,
    storage: StorageProvider | None = None,
    realtime: RealtimeProvider | None = None,
    worker: WorkerFactory | None = None,
    clock: Clock | None = None,
    google: GoogleVerifier | None = None,
    email: EmailSender | None = None,
) -> AsyncIterator[Services]:
    """
    Check the settings, connect, and build `Services`; close what was opened on the way out.

    Development and tests bring the schema up to date. Production never migrates by itself: it refuses
    to start on a database whose migrations are behind (`python -m app.cli migrate`).

    A `mongo`, `storage`, `realtime` or `email` sender passed in is used as given and left open on exit;
    tests pass theirs. `worker` is a factory, because a worker needs the other services: it receives them (with a
    NullWorker in its place) and must keep only what it needs. The worker it returns is stopped on exit
    but never started here: the web app starts it, the CLI does not.
    """
    problems = settings_problems(settings)
    if problems:
        raise ConfigError(problems)
    async with AsyncExitStack() as stack:
        secrets = SecretBox.from_settings(settings)
        if mongo is None:
            mongo = await Mongo.connect(
                cast(str, settings.mongodb_uri),
                settings.mongodb_db,
                minPoolSize=settings.mongodb_min_pool,
            )
            stack.push_async_callback(mongo.close)
        if settings.is_production:
            if not await mongo.schema_is_current():
                raise ConfigError(
                    ["database migrations are behind: run `python -m app.cli migrate`"]
                )
        else:
            await mongo.migrate()
        if storage is None:
            storage = await asyncio.to_thread(build_storage, settings)
        if realtime is None:
            if settings.openai_api_key:
                # Built off the loop: httpx reads its CA bundle from disk when a client is made.
                http = await asyncio.to_thread(httpx.AsyncClient, timeout=15)
                stack.push_async_callback(http.aclose)
                realtime = OpenAIProvider(
                    settings.openai_api_key, settings.realtime_model, settings.realtime_voice, http
                )
            else:
                realtime = MockProvider()
        if google is None and settings.google_client_id:
            google_http = await asyncio.to_thread(httpx.AsyncClient, timeout=10)
            stack.push_async_callback(google_http.aclose)
            google = JwksGoogleVerifier(settings.google_client_id, google_http)
        services = Services(
            settings=settings,
            mongo=mongo,
            secrets=secrets,
            hasher=PasswordHasher(),
            storage=storage,
            realtime=realtime,
            worker=NullWorker(),
            clock=clock or SystemClock(),
            google=google,
            email=email or build_sender(settings),
            token_limiter=RateLimiter(settings.api_token_rate_per_minute),
        )
        if worker is not None:
            services = replace(services, worker=worker(services))
            stack.push_async_callback(services.worker.stop)
        yield services
