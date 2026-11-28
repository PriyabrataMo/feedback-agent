import logging
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from . import docs_tools, logs
from .api_errors import install_error_handlers
from .config import Settings
from .db import Unavailable
from .http import ApiError, cors_headers, origin_known
from .integrations.providers import provider_client
from .integrations.queue import Queue
from .integrations.worker import DeliveryWorker
from .logs import RequestLog
from .openapi import install_openapi
from .projects import ProjectRegistry, dev_registry
from .realtime import RealtimeProvider
from .realtime.calls import CallReaper
from .realtime.mock import MockProvider
from .realtime.openai import OpenAIProvider
from .routes import (
    comments,
    dashboard,
    device,
    install,
    integrations,
    mcp,
    org_sessions,
    sdk,
    session_issues,
    storage,
    tokens,
    views,
    waitlist,
)
from .sessions import SessionStore
from .state import open_services
from .storage import LocalStorage
from .tenancy.sdk_keys import SdkKeys
from .worker import TicketSettings, TicketWorker


def create_app(
    settings: Settings | None = None,
    *,
    projects: ProjectRegistry | None = None,
    realtime: RealtimeProvider | None = None,
    ticket_settings: TicketSettings | None = None,
    ticket_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    logs.configure()  # after Settings.from_env has read .env (LOG_LEVEL), and after uvicorn set its loggers up
    http_client = httpx.AsyncClient(timeout=15)
    # Separate client for Linear / webhooks / the summary LLM. Tests inject one on httpx.MockTransport.
    ticket_http = ticket_client or provider_client(settings)

    # With a database configured this is the whole platform: accounts, organisations, projects and
    # their keys (routes/dashboard.py) next to the widget's data plane. Without one it is the data
    # plane alone, on the built-in dev project, which is all the SDK demo needs.
    platform = bool(settings.mongodb_uri and settings.mongodb_uri.strip())

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with AsyncExitStack() as stack:
            if platform:
                # Refuses to start on settings or a schema it cannot run with (app/state.py).
                # Development runs the delivery worker in-process; production runs `python -m app.worker`.
                factory = (
                    (lambda s: DeliveryWorker(s, client=ticket_http))
                    if settings.delivery_worker_in_api
                    else None
                )
                services = await stack.enter_async_context(open_services(settings, worker=factory))
                app.state.services = services
                app.state.sdk_keys = SdkKeys(services.mongo)
                await services.worker.start()
            await app.state.worker.start()
            yield
            await (
                app.state.reaper.aclose()
            )  # end the calls still open, while the provider can still hear it
            await app.state.worker.stop()
            await http_client.aclose()
            if ticket_client is None:
                await ticket_http.aclose()

    # The machine API documents itself at /api/v1/openapi.json (app/openapi.py); the generated /docs and
    # /openapi.json would describe the widget's data plane too, so they are off.
    app = FastAPI(
        title="Showbug API", lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    app.state.settings = settings
    app.state.ticket_http = ticket_http
    app.state.log = logging.getLogger("showbug_api")
    # The built-in dev project and its well-known key exist in development only: in production every
    # key is one an organisation created.
    app.state.projects = projects or (
        ProjectRegistry([]) if settings.is_production else dev_registry()
    )
    app.state.store = SessionStore(str(settings.data_dir / "sessions.db"))
    app.state.local_storage = LocalStorage(
        settings.data_dir / "objects", settings.dev_storage_secret
    )
    app.state.worker = TicketWorker(
        store=app.state.store,
        projects=app.state.projects,
        settings=ticket_settings or TicketSettings.from_env(openai_api_key=settings.openai_api_key),
        client=ticket_http,
    )
    if realtime is not None:
        app.state.realtime = realtime
    elif settings.openai_api_key:
        app.state.realtime = OpenAIProvider(
            settings.openai_api_key, settings.realtime_model, settings.realtime_voice, http_client
        )
    else:
        app.state.realtime = MockProvider()
    app.state.reaper = CallReaper(app.state.realtime, app.state.log)

    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError):
        return JSONResponse(
            {"error": exc.code},
            status_code=exc.status,
            headers=cors_headers(exc.origin) if exc.origin else None,
        )

    @app.middleware("http")
    async def preflight(request: Request, call_next):
        # The public key isn't available on a preflight, so allow any origin some project allows;
        # the real gate (key + origin) runs on the actual request. The waitlist form is no project's: its
        # route answers its own preflight, for the landing origins only (routes/waitlist.py).
        if (
            request.method == "OPTIONS"
            and request.url.path.startswith("/api/v1/")
            and request.url.path != waitlist.PATH
        ):
            origin = request.headers.get("origin")
            known = await origin_known(app.state, origin)
            return Response(status_code=204, headers=cors_headers(origin if known else None))
        return await call_next(request)

    app.add_middleware(RequestLog)  # added last, so outermost: it times and tags everything above

    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "realtime": app.state.realtime.__class__.__name__}

    @app.get("/readyz")
    async def readyz():
        """Unlike /healthz this asks MongoDB, so a deploy can wait for an API that can really serve."""
        if platform:
            services = app.state.services
            try:
                await services.mongo.ping()
                now = services.clock.now()
                queue = await Queue(services.mongo).stats(now)
                jobs = await Queue(services.mongo, "job_queue", "jobs").stats(now)
            except Unavailable:
                return JSONResponse({"ok": False}, status_code=503)
            return {"ok": True, "deliveries": queue, "jobs": jobs}
        return {"ok": True}

    app.include_router(sdk.router)
    app.include_router(storage.router)
    if platform:
        # The control plane answers failures in one shape (app/api_errors.py). Installed only here so
        # the data plane without a database keeps the responses its SDK was built against.
        install_error_handlers(app)
        app.include_router(dashboard.router)
        app.include_router(device.router)
        app.include_router(install.router)
        app.include_router(org_sessions.router)
        app.include_router(session_issues.router)
        app.include_router(comments.router)
        app.include_router(integrations.router)
        app.include_router(integrations.connections)
        app.include_router(integrations.public)
        app.include_router(tokens.router)
        app.include_router(views.router)
        app.include_router(mcp.router)
        docs_tools.register()  # `search_docs` and `get_doc`, for every token
        app.include_router(waitlist.router)
        install_openapi(app)
    return app
