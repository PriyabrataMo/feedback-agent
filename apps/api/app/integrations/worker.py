"""
The delivery worker: claims due deliveries and sends each to its destination, and claims due email jobs
(invitations) and sends those (app/mail/jobs.py). Runs as its own process (`python -m app.worker`); any
number of them can share the queues. See docs/integrations.md.
"""

import asyncio
import json
import logging
import os
import secrets
import socket
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import httpx

from .. import logs
from ..mail import jobs as mail_jobs
from ..state import Services
from ..tenancy import finalize, lifecycle, project_deletion
from ..tenancy import jobs as queue_jobs
from ..tenancy.recordings import iso
from ..tenancy.scope import OrgScope, ProjectScope
from ..tickets import TicketDraft, TicketError, TicketResult
from ..tickets.linear import LinearSink
from ..tickets.sanitize import clean_line
from ..worker.settings import TicketSettings
from . import connections, github, linear, webhook
from .connections import CONNECTION_SECRETS
from .destinations import RATE_PER_MINUTE, SECRETS, open_, seal
from .queue import PERMANENT_ATTEMPTS, TRACKERS, Queue, backoff, new_delivery, wants
from .ssrf import Resolver, system_resolver
from .summary import ensure_draft

log = logging.getLogger("showbug.deliveries")

JOB_TIMEOUT = 120.0
STOP_GRACE = 20.0
TICK_EVERY = 300.0  # seconds between asking for lifecycle work (app/tenancy/lifecycle.py)
IDLE_MIN, IDLE_MAX = 0.5, 5.0
BREAKER_AFTER = 5  # consecutive endpoint failures that open a destination's circuit
BREAKER_MAX = 3600.0

type Handler = Callable[[dict[str, Any]], Awaitable[None]]
# What each kind of job in the `jobs` queue runs (app/tenancy/jobs.py).
JOBS: dict[str, queue_jobs.Handler] = {
    "finalize": finalize.run,
    "expire": lifecycle.expire,
    "purge_org": lifecycle.purge_org,
    "purge_project": project_deletion.purge_project,
}


def _emit(outcome: str, doc: dict[str, Any], **fields: Any) -> None:
    log.info(
        json.dumps(
            {
                "msg": "delivery",
                "outcome": outcome,
                "delivery": doc["_id"],
                "destination": doc["destination_id"],
                "project": doc["project_id"],
                "kind": doc["kind"],
                "event": doc["event"],
                "attempt": doc.get("attempts"),
                **fields,
            },
            default=str,
        )
    )


class DeliveryWorker:
    def __init__(
        self,
        services: Services,
        *,
        client: httpx.AsyncClient,
        concurrency: int | None = None,
        owner: str | None = None,
        resolve: Resolver = system_resolver,
        heartbeat: str | None = None,
    ):
        self._services, self._client, self._resolve = services, client, resolve
        self._mongo, self._box, self._clock = services.mongo, services.secrets, services.clock
        settings = services.settings
        self._concurrency = concurrency or settings.worker_concurrency
        self.owner = owner or f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"
        self._queue = Queue(self._mongo)
        self._mail = Queue(self._mongo, "email_queue", "email_jobs")
        self._jobs = Queue(self._mongo, "job_queue", "jobs")
        self._scheduler = project_deletion.Scheduler(services)
        self._next_tick = 0.0
        self._tickets = replace(
            TicketSettings.from_env(openai_api_key=settings.openai_api_key),
            dashboard_base_url=settings.dashboard_base_url,
        )
        self._github = (
            github.AppTokens(client, settings.github_app_id, settings.github_app_private_key)
            if settings.github_app_id and settings.github_app_private_key
            else None
        )
        self._heartbeat = heartbeat
        self._wake = asyncio.Event()
        self._stopping = False
        self._loop_task: asyncio.Task | None = None
        self._running: dict[str, asyncio.Task] = {}

    # --- lifecycle ---------------------------------------------------------------------------------

    def wake(self) -> None:
        self._wake.set()

    async def start(self) -> None:
        if self._loop_task is None:
            self._stopping = False
            self._loop_task = asyncio.create_task(self._loop(), name="delivery-claims")

    async def stop(self, grace: float = STOP_GRACE) -> None:
        """Stop claiming, let running jobs finish for `grace` seconds, then release the rest."""
        if self._loop_task is None:
            return
        self._stopping = True
        self._wake.set()
        await asyncio.gather(self._loop_task, return_exceptions=True)
        self._loop_task = None
        if self._running:
            _, late = await asyncio.wait(list(self._running.values()), timeout=grace)
            left = [i for i, t in self._running.items() if t in late]
            for task in late:
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)
            now = (
                self._clock.now()
            )  # ids are unique across queues, so each release takes only its own
            released = await self._queue.release(self.owner, left, now)
            released += await self._mail.release(self.owner, left, now)
            released += await self._jobs.release(self.owner, left, now)
            if released:
                log.warning(json.dumps({"msg": "released leases on shutdown", "count": released}))

    async def _loop(self) -> None:
        slots = asyncio.Semaphore(self._concurrency)
        idle = IDLE_MIN
        while not self._stopping:
            await slots.acquire()
            if self._stopping:  # set by stop() while we waited
                slots.release()  # type: ignore[unreachable]
                break
            try:
                claimed = await self._claim()
            except Exception:
                log.exception("claim failed")
                claimed = None
                idle = IDLE_MAX
            await self._beat()
            await self._tick()
            if claimed is None:
                slots.release()
                await self._nap(idle)
                idle = min(idle * 2, IDLE_MAX)
                continue
            doc, handler = claimed
            idle = IDLE_MIN
            task = asyncio.create_task(self._job(doc, handler))
            self._running[doc["_id"]] = task
            task.add_done_callback(self._done(doc["_id"], slots))

    async def _claim(self) -> tuple[dict[str, Any], Handler] | None:
        """The next due job. Mail goes first (a person is waiting on an invitation), then deliveries."""
        now = self._clock.now()
        if doc := await self._mail.claim(self.owner, now):
            return doc, self._send_mail
        if doc := await self._queue.claim(self.owner, now):
            return doc, self.process
        if doc := await self._jobs.claim(self.owner, now):
            return doc, self._run_job
        return None

    async def _send_mail(self, doc: dict[str, Any]) -> None:
        await mail_jobs.process(self._services, doc, self.owner)

    async def _run_job(self, doc: dict[str, Any]) -> None:
        await queue_jobs.process(self._services, doc, self.owner, JOBS)

    async def _tick(self) -> None:
        """Every few minutes, put the lifecycle work that is due on the queue. Never fatal."""
        if time.monotonic() < self._next_tick or not self._services.settings.lifecycle:
            return
        self._next_tick = time.monotonic() + TICK_EVERY
        try:
            if await self._scheduler.tick():
                self.wake()
        except Exception:
            log.exception("scheduling lifecycle work failed")

    def _done(self, delivery_id: str, slots: asyncio.Semaphore) -> Any:
        def done(_task: asyncio.Task) -> None:
            self._running.pop(delivery_id, None)
            slots.release()

        return done

    async def _nap(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except TimeoutError:
            pass
        self._wake.clear()

    async def _beat(self) -> None:
        if self._heartbeat:
            path = self._heartbeat
            await asyncio.to_thread(lambda: open(path, "w").close())

    async def _job(self, doc: dict[str, Any], handler: Handler) -> None:
        try:
            with logs.context(job=doc["_id"], org=doc.get("org_id"), project=doc.get("project_id")):
                async with asyncio.timeout(JOB_TIMEOUT):
                    await handler(doc)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("job crashed: %s", doc["_id"])

    async def run_once(self) -> bool:
        """Claim and process one job (mail first, then a delivery) inline. For tests and the CLI."""
        claimed = await self._claim()
        if claimed is None:
            return False
        doc, handler = claimed
        await handler(doc)
        return True

    # --- one delivery ------------------------------------------------------------------------------

    async def process(self, doc: dict[str, Any]) -> None:
        now = self._clock.now()
        views = self._mongo.project(ProjectScope.of_row(doc))
        if await self._project_deleting(doc):
            # Its owner deleted it: nothing is sent for it, and nothing is lost if an operator brings it back.
            return await self._defer(views, doc, now + timedelta(hours=1), "project_deleting")
        dest = await views.coll("destinations").find_one(
            {"_id": doc["destination_id"]}, reveal=SECRETS
        )
        if dest is None:
            return await self._settle(
                views, doc, {"status": "cancelled", "done_at": now}, "cancelled"
            )
        if dest["status"] == "paused":
            return await self._defer(views, doc, now + timedelta(minutes=10), "paused")
        if dest["status"] != "active":
            return await self._give_up(views, doc, "destination is not connected")
        conn: dict[str, Any] | None = None
        if dest["kind"] in TRACKERS:
            conn = await self._connection(doc, dest)
            if conn is None:
                return await self._give_up(views, doc, "destination is not connected to an account")
            if conn["status"] != "active":
                return await self._give_up(
                    views, doc, f"the {dest['kind']} connection needs to be reconnected"
                )
        open_until = (dest.get("health") or {}).get("open_until")
        if open_until and open_until > now:
            return await self._defer(views, doc, open_until, "circuit_open")
        if not await self._take_rate(views, dest, now):
            window_end = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
            return await self._defer(views, doc, window_end, "rate_limited")

        started = time.monotonic()
        try:
            result, code = await self._send(views, doc, dest, conn, now)
        except TicketError as exc:
            await self._fail(views, doc, dest, exc, _ms(started))
        except Exception as exc:
            log.exception("delivery %s crashed", doc["_id"])
            error = TicketError(f"internal error: {type(exc).__name__}", retryable=True)
            await self._fail(views, doc, dest, error, _ms(started))
        else:
            await self._succeed(doc, dest, result, code, _ms(started))

    async def _project_deleting(self, doc: dict[str, Any]) -> bool:
        project = await (
            self._mongo.org(OrgScope.of_row(doc))
            .coll("projects")
            .find_one({"_id": doc["project_id"]}, projection={"status": 1})
        )
        return project is not None and project["status"] == "deleting"

    async def _send(
        self,
        views: Any,
        doc: dict[str, Any],
        dest: dict[str, Any],
        conn: dict[str, Any] | None,
        now: datetime,
    ) -> tuple[TicketResult | None, int | None]:
        draft: TicketDraft | None = None
        session: dict[str, Any] | None = None
        if doc["event"] == "session.completed":
            session = await views.coll("sessions").find_one({"_id": doc["session_id"]})
            if session is None:
                raise TicketError("the session no longer exists")
            draft = replace(await self._draft(views, session), idempotency_key=doc["key"])
            if edited := doc.get("data"):
                # A send by hand (app/integrations/issues.py) carries the title and body the person settled on.
                draft = replace(
                    draft,
                    title=edited.get("title") or draft.title,
                    body_markdown=edited.get("body") or draft.body_markdown,
                )
        config = dest.get("config") or {}
        if dest["kind"] == "linear":
            assert draft is not None and conn is not None
            return await self._linear(conn, config, draft, now), 200
        if dest["kind"] == "github":
            assert draft is not None and conn is not None
            sink = github.GitHubSink(
                self._client,
                await self._github_token(conn, config),
                config["repo"],
                [str(x) for x in config.get("labels") or []],
            )
            result = await sink.create(
                draft,
                delivery_id=doc["_id"],
                since=doc["created_at"] - timedelta(minutes=10),
                look_first=doc["attempts"] > 1,
            )
            return result, 201
        secrets_ = [open_(self._box, dest, "secret_enc", "webhook") or ""]
        until = dest.get("previous_secret_until")
        if until and until > now and dest.get("previous_secret_enc"):
            secrets_.append(open_(self._box, dest, "previous_secret_enc", "webhook_previous") or "")
        data = _event_data(doc, session, draft)
        body = webhook.encode(doc["event_id"], doc["event"], iso(doc["created_at"]) or "", data)
        code = await webhook.send(
            self._client,
            config["url"],
            event_id=doc["event_id"],
            body=body,
            secrets_=secrets_,
            production=self._services.settings.is_production,
            resolve=self._resolve,
        )
        return None, code

    async def _linear(
        self,
        conn: dict[str, Any],
        config: dict[str, Any],
        draft: TicketDraft,
        now: datetime,
    ) -> TicketResult:
        oauth = conn["auth"] == "oauth"
        token = open_(self._box, conn, "secret_enc", "token") or ""
        expires = conn.get("token_expires_at")
        if oauth and expires and expires - timedelta(minutes=2) < now:
            token = await self._refresh_linear(conn, now)

        def sink(api_key: str) -> LinearSink:
            return LinearSink(
                api_key=api_key,
                team_id=str(config["team_id"]),
                label_ids=[str(x) for x in config.get("label_ids") or []],
                project_id=config.get("linear_project_id") or None,
                client=self._client,
                attempts=1,
                bearer=oauth,
            )

        try:
            return await sink(token).create(draft)
        except TicketError as exc:
            if not (exc.auth and oauth and conn.get("refresh_enc")):
                raise
        return await sink(await self._refresh_linear(conn, now)).create(draft)

    async def _refresh_linear(self, conn: dict[str, Any], now: datetime) -> str:
        settings = self._services.settings
        refresh_token = open_(self._box, conn, "refresh_enc", "refresh")
        if not refresh_token or not settings.linear_client_id or not settings.linear_client_secret:
            raise TicketError("Linear access expired; reconnect Linear", auth=True)
        rows = self._mongo.org(OrgScope(conn["org_id"])).coll("connections")
        try:
            tokens = await linear.refresh(
                self._client,
                refresh_token=refresh_token,
                client_id=settings.linear_client_id,
                client_secret=settings.linear_client_secret,
                now=now,
            )
        except TicketError:
            # Linear rotates the refresh token: when another delivery of this connection refreshed first, use its.
            fresh = await rows.find_one({"_id": conn["_id"]}, reveal=CONNECTION_SECRETS)
            if fresh is not None and fresh.get("secret_enc") != conn.get("secret_enc"):
                conn.update(fresh)
                return open_(self._box, fresh, "secret_enc", "token") or ""
            raise
        update = {
            "secret_enc": seal(self._box, conn, "token", tokens.access),
            "refresh_enc": seal(self._box, conn, "refresh", tokens.refresh)
            if tokens.refresh
            else None,
            "token_expires_at": tokens.expires_at,
            "updated_at": now,
        }
        await rows.update_one({"_id": conn["_id"]}, {"$set": update})
        conn.update(update)
        return tokens.access

    async def _github_token(self, conn: dict[str, Any], config: dict[str, Any]) -> str:
        if conn["auth"] == "pat":
            return open_(self._box, conn, "secret_enc", "token") or ""
        if self._github is None:
            raise TicketError("the GitHub App is not configured on this server", retryable=True)
        return await self._github.token(
            str(conn["config"]["installation_id"]), config.get("repo_id")
        )

    async def _connection(self, doc: dict[str, Any], dest: dict[str, Any]) -> dict[str, Any] | None:
        if not dest.get("connection_id"):
            return None
        return await (
            self._mongo.org(OrgScope.of_row(doc))
            .coll("connections")
            .find_one({"_id": dest["connection_id"]}, reveal=CONNECTION_SECRETS)
        )

    async def _draft(self, views: Any, row: dict[str, Any]) -> TicketDraft:
        return await ensure_draft(views, row, self._tickets, self._client)

    # --- outcomes ----------------------------------------------------------------------------------

    def _mine(self, doc: dict[str, Any]) -> dict[str, Any]:
        return {"_id": doc["_id"], "lease_owner": self.owner, "status": "running"}

    async def _settle(
        self, views: Any, doc: dict[str, Any], fields: dict[str, Any], outcome: str
    ) -> None:
        now = self._clock.now()
        await views.coll("deliveries").update_one(
            self._mine(doc),
            {"$set": {**fields, "lease_until": None, "lease_owner": None, "updated_at": now}},
        )
        _emit(outcome, doc)

    async def _give_up(self, views: Any, doc: dict[str, Any], message: str) -> None:
        """Dead without an attempt: there is nowhere to send it. Visible in the log, and retryable once fixed."""
        now = self._clock.now()
        await self._settle(
            views, doc, {"status": "dead", "done_at": now, "last_error": message}, "dead"
        )
        await self._ticket_failed(views, doc, message)

    async def _ticket_failed(self, views: Any, doc: dict[str, Any], message: str) -> None:
        if doc["kind"] in TRACKERS and doc["event"] == "session.completed":
            await views.coll("sessions").update_one(
                {"_id": doc["session_id"], "ticket_status": {"$ne": "created"}},
                {"$set": {"ticket_status": "failed", "ticket_error": message}},
            )

    async def _defer(self, views: Any, doc: dict[str, Any], until: datetime, why: str) -> None:
        """Not attempted (paused, circuit open, over the rate): put it back without spending an attempt."""
        now = self._clock.now()
        await views.coll("deliveries").update_one(
            self._mine(doc),
            {
                "$set": {
                    "status": "pending",
                    "next_attempt_at": until,
                    "lease_until": None,
                    "lease_owner": None,
                    "updated_at": now,
                },
                "$inc": {"attempts": -1},
            },
        )
        _emit("deferred", doc, reason=why, until=until)

    async def _take_rate(self, views: Any, dest: dict[str, Any], now: datetime) -> bool:
        window = now.strftime("%Y%m%d%H%M")
        limit = RATE_PER_MINUTE[dest["kind"]]
        coll = views.coll("destinations")
        same = await coll.update_one(
            {"_id": dest["_id"], "rate.window": window, "rate.count": {"$lt": limit}},
            {"$inc": {"rate.count": 1}},
        )
        if same.matched:
            return True
        fresh = await coll.update_one(
            {"_id": dest["_id"], "rate.window": {"$ne": window}},
            {"$set": {"rate": {"window": window, "count": 1}}},
        )
        return fresh.matched > 0

    async def _fail(
        self, views: Any, doc: dict[str, Any], dest: dict[str, Any], exc: TicketError, latency: int
    ) -> None:
        now = self._clock.now()
        attempts = doc["attempts"]
        dead = attempts >= doc["max_attempts"] or (
            not exc.retryable and attempts >= PERMANENT_ATTEMPTS
        )
        message = clean_line(exc.message, 300)
        fields: dict[str, Any] = {
            "last_error": message,
            "last_code": exc.status,
            "last_latency_ms": latency,
            "lease_until": None,
            "lease_owner": None,
            "updated_at": now,
        }
        if dead:
            fields |= {"status": "dead", "done_at": now}
        else:
            fields |= {
                "status": "pending",
                "next_attempt_at": now + timedelta(seconds=backoff(attempts, exc.retry_after)),
            }
        res = await views.coll("deliveries").update_one(self._mine(doc), {"$set": fields})
        if res.matched == 0:
            return _emit("lease_lost", doc)
        _emit("dead" if dead else "retry", doc, error=message, code=exc.status, latency_ms=latency)

        dests = views.coll("destinations")
        health: dict[str, Any] = {"health.last_error": message, "health.last_error_at": now}
        if exc.retryable:
            row = await dests.find_one_and_update(
                {"_id": dest["_id"]}, {"$inc": {"health.failures": 1}, "$set": health}
            )
            failures = ((row or {}).get("health") or {}).get("failures", 0)
            if failures >= BREAKER_AFTER:
                until = now + timedelta(
                    seconds=min(60 * 2 ** (failures - BREAKER_AFTER), BREAKER_MAX)
                )
                await dests.update_one({"_id": dest["_id"]}, {"$set": {"health.open_until": until}})
                await views.coll("deliveries").update_many(
                    {
                        "destination_id": dest["_id"],
                        "status": "pending",
                        "next_attempt_at": {"$lt": until},
                    },
                    {"$set": {"next_attempt_at": until}},
                )
                log.warning(
                    json.dumps(
                        {"msg": "circuit open", "destination": dest["_id"], "until": until},
                        default=str,
                    )
                )
        else:
            await dests.update_one({"_id": dest["_id"]}, {"$set": health})
            if exc.auth and dead and dest.get("connection_id"):
                # Credentials the provider refuses belong to the connection: stop every destination using them.
                await connections.mark_error(
                    self._services, OrgScope.of_row(doc), dest["connection_id"], message
                )
        if dead:
            await self._ticket_failed(views, doc, message)

    async def _succeed(
        self,
        doc: dict[str, Any],
        dest: dict[str, Any],
        result: TicketResult | None,
        code: int | None,
        latency: int,
    ) -> None:
        now = self._clock.now()
        scope = ProjectScope.of_row(doc)
        url = result.url if result and result.url and result.url.startswith("https://") else None

        async def body(tx: Any) -> bool:
            views = tx.project(scope)
            res = await views.coll("deliveries").update_one(
                self._mine(doc),
                {
                    "$set": {
                        "status": "succeeded",
                        "external_id": result.external_id[:200] if result else None,
                        "external_url": url,
                        "last_code": code,
                        "last_latency_ms": latency,
                        "last_error": None,
                        "lease_until": None,
                        "lease_owner": None,
                        "done_at": now,
                        "updated_at": now,
                    }
                },
            )
            if res.matched == 0:
                return False
            if doc["kind"] in TRACKERS and doc["event"] == "session.completed" and result:
                await views.coll("sessions").update_one(
                    {"_id": doc["session_id"]},
                    {
                        "$set": {
                            "ticket_status": "created",
                            "ticket_url": url,
                            "ticket_external_id": result.external_id,
                            "ticket_error": None,
                        }
                    },
                )
                hooks = await views.coll("destinations").find(
                    {"kind": "webhook", "status": {"$in": ["active", "paused"]}}, limit=20
                )
                for hook in hooks:
                    if wants(hook, "ticket.created"):
                        data = {
                            "provider": doc["kind"],
                            "external_id": result.external_id,
                            "url": url,
                        }
                        await views.coll("deliveries").insert_one(
                            new_delivery(
                                hook, doc["session_id"], "ticket.created", now, data, dest["_id"]
                            )
                        )
            await views.coll("destinations").update_one(
                {"_id": dest["_id"]},
                {
                    "$set": {
                        "health.failures": 0,
                        "health.open_until": None,
                        "health.last_ok_at": now,
                        # What failed before is over: nothing is wrong now.
                        "health.last_error": None,
                        "health.last_error_at": None,
                    }
                },
            )
            return True

        if await self._mongo.transaction(body):
            _emit(
                "succeeded",
                doc,
                code=code,
                latency_ms=latency,
                external=result and result.external_id,
            )
            self.wake()
        else:
            _emit("lease_lost", doc)


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _event_data(
    doc: dict[str, Any], session: dict[str, Any] | None, draft: TicketDraft | None
) -> dict[str, Any]:
    base = {
        "session_id": doc["session_id"],
        "project_id": doc["project_id"],
        "org_id": doc["org_id"],
    }
    if doc["event"] == "ticket.created":
        return {**base, "ticket": doc.get("data") or {}}
    assert session is not None and draft is not None
    return {
        **base,
        "session": {
            "url": session.get("url"),
            "started_at": iso(session.get("started_at")),
            "ended_at": iso(session.get("ended_at")),
            "recording_url": draft.recording_url,
        },
        "report": {
            k: v for k, v in draft.to_dict().items() if k not in ("idempotency_key", "labels")
        },
    }
