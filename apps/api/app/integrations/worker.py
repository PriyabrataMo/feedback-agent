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

from .. import logs, notifications
from ..mail import jobs as mail_jobs
from ..state import Services
from ..tenancy import finalize, lifecycle, usage
from ..tenancy import jobs as queue_jobs
from ..tenancy.recordings import iso
from ..tenancy.scope import OrgScope, ProjectScope
from ..tickets import TicketDraft, TicketError, TicketResult
from ..tickets.linear import LinearSink
from ..tickets.sanitize import clean_line
from ..worker.settings import TicketSettings
from ..worker.summarize import SummaryUnavailable
from . import connections, github, public_demo, slack, webhook
from .connections import CONNECTION_SECRETS
from .destinations import RATE_PER_MINUTE, SECRETS, open_
from .queue import (
    PERMANENT_ATTEMPTS,
    TRACKERS,
    Queue,
    backoff,
    new_delivery,
    tickets_left_behind,
    wants,
)
from .ssrf import Resolver, system_resolver
from .summary import ensure_draft

log = logging.getLogger("showbug.deliveries")

JOB_TIMEOUT = 120.0
STOP_GRACE = 20.0
TICK_EVERY = 300.0  # seconds between asking for lifecycle work (app/tenancy/lifecycle.py)
IDLE_MIN, IDLE_MAX = 0.5, 5.0
BREAKER_AFTER = 5  # consecutive endpoint failures that open a destination's circuit
BREAKER_MAX = 3600.0
EXHAUSTED = "the last attempt never finished (it timed out or its worker stopped)"

type Handler = Callable[[dict[str, Any]], Awaitable[None]]
# What each kind of job in the `jobs` queue runs (app/tenancy/jobs.py).
JOBS: dict[str, queue_jobs.Handler] = {
    "finalize": finalize.run,
    "expire": lifecycle.expire,
    "purge_org": lifecycle.purge_org,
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
        # An email job that dies must also mark its invite (app/mail/jobs.py), so it keeps no attempt limit here.
        self._mail = Queue(self._mongo, "email_queue", "email_jobs", max_attempts=None)
        self._jobs = Queue(self._mongo, "job_queue", "jobs", max_attempts=queue_jobs.MAX_ATTEMPTS)
        self._scheduler = lifecycle.Scheduler(services)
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
        # The last heartbeat was written: a failure is logged when this turns False, not on every turn.
        self._beating = True
        self._wake = asyncio.Event()
        self._stopping = False
        self._parked = False  # the loop waits for a free slot, holding no claimed job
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
        if self._parked:  # every slot is busy: waiting for one to free up would eat into the grace
            self._loop_task.cancel()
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
            self._parked = True
            try:
                await slots.acquire()
            finally:
                self._parked = False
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
        """
        The next due job. An invitation goes first (a person is waiting on it), then a delivery, then a
        notification email, which can wait a moment, then the lifecycle work (finalize, expire, purge).
        """
        now = self._clock.now()
        for dead in await self._queue.sweep_exhausted(now, EXHAUSTED):
            _emit("dead", dead, error=EXHAUSTED)
            await notifications.delivery_failed(self._services, dead, EXHAUSTED)
            await self._ticket_failed(
                self._mongo.project(ProjectScope.of_row(dead)), dead, EXHAUSTED
            )
        for dead in await self._jobs.sweep_exhausted(now, EXHAUSTED):
            queue_jobs.emit("dead", dead, error=EXHAUSTED)
        if doc := await self._mail.claim(self.owner, now, {"kind": mail_jobs.KIND}):
            return doc, self._send_mail
        if doc := await self._queue.claim(self.owner, now):
            return doc, self.process
        if doc := await self._mail.claim(self.owner, now):
            return doc, self._send_mail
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
        """The heartbeat only tells the host the loop is alive: a file it cannot write is logged, never fatal."""
        if not self._heartbeat:
            return
        path = self._heartbeat
        try:
            await asyncio.to_thread(lambda: open(path, "w").close())
        except OSError as exc:
            if self._beating:
                log.warning(
                    json.dumps({"msg": "heartbeat not written", "path": path, "error": str(exc)})
                )
            self._beating = False
        else:
            self._beating = True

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
        dest = await views.coll("destinations").find_one(
            {"_id": doc["destination_id"]}, reveal=SECRETS
        )
        if dest is None:
            await self._settle(views, doc, {"status": "cancelled", "done_at": now}, "cancelled")
            return await tickets_left_behind(views, [doc["session_id"]])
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
        except slack.Skipped as skip:
            fields = {"status": "cancelled", "done_at": now, "last_error": skip.reason}
            await self._settle(views, doc, fields, "skipped")
            if isinstance(skip, public_demo.Flagged):
                await views.coll("sessions").update_one(
                    {"_id": doc["session_id"], "ticket_status": {"$ne": "created"}},
                    {"$set": {"ticket_status": "skipped", "ticket_skip_reason": "moderation"}},
                )
        except TicketError as exc:
            await self._fail(views, doc, dest, exc, _ms(started))
        except Exception as exc:
            log.exception("delivery %s crashed", doc["_id"])
            error = TicketError(f"internal error: {type(exc).__name__}", retryable=True)
            await self._fail(views, doc, dest, error, _ms(started))
        else:
            await self._succeed(doc, dest, result, code, _ms(started))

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
            last_try = doc["attempts"] >= doc["max_attempts"]
            draft = replace(await self._draft(views, session, last_try), idempotency_key=doc["key"])
        config = dest.get("config") or {}
        if dest["kind"] == "slack":
            assert draft is not None and session is not None
            return None, await self._slack(views, doc, dest, session, draft)
        if dest["kind"] == "linear":
            assert draft is not None and conn is not None
            return await self._linear(conn, config, draft), 200
        if dest["kind"] == "github":
            assert draft is not None and conn is not None
            if session is not None and await self._public_demo(doc):
                draft = replace(draft, body_markdown=public_demo.public_body(session, draft))
                await public_demo.moderate(
                    self._client,
                    self._tickets,
                    f"{draft.title}\n\n{draft.body_markdown}",
                    production=self._services.settings.is_production,
                )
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
                # Tried before: this or an earlier attempt (one retried by hand starts again at 0) may have made it.
                look_first=doc["attempts"] > 1 or bool(doc.get("last_error")),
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

    async def _slack(
        self,
        views: Any,
        doc: dict[str, Any],
        dest: dict[str, Any],
        session: dict,
        draft: TicketDraft,
    ) -> int:
        if not slack.passes((dest.get("config") or {}).get("min_severity"), draft.severity):
            raise slack.Skipped("below the minimum severity of this Slack channel")
        project = await (
            self._mongo.org(OrgScope.of_row(doc))
            .coll("projects")
            .find_one({"_id": doc["project_id"]}, projection={"name": 1})
        )
        user = session.get("end_user") or {}
        message = slack.report_message(
            title=draft.title,
            severity=draft.severity,
            area=draft.area,
            summary=draft.summary,
            expected=draft.expected,
            actual=draft.actual,
            page=((session.get("env") or {}).get("page")) or draft.page_url,
            reporter=user.get("userId") or user.get("email") or "",
            project=(project or {}).get("name") or "",
            url=draft.recording_url,
            ticket_url=session.get("ticket_url"),
        )
        url = open_(self._box, dest, "secret_enc", "slack") or ""
        return await slack.post(self._client, url, message)

    async def _linear(
        self, conn: dict[str, Any], config: dict[str, Any], draft: TicketDraft
    ) -> TicketResult:
        oauth = conn["auth"] == "oauth"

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

        return await connections.with_linear_token(
            self._services, conn, self._client, lambda token: sink(token).create(draft)
        )

    async def _github_token(self, conn: dict[str, Any], config: dict[str, Any]) -> str:
        if conn["auth"] == "pat":
            return open_(self._box, conn, "secret_enc", "token") or ""
        if self._github is None:
            raise TicketError("the GitHub App is not configured on this server", retryable=True)
        return await self._github.token(
            str(conn["config"]["installation_id"]), config.get("repo_id")
        )

    async def _public_demo(self, doc: dict[str, Any]) -> bool:
        """Whether the report is the public demo's (docs/public-demo.md): its issue is public, so it is written for that."""
        project = await (
            self._mongo.org(OrgScope.of_row(doc))
            .coll("projects")
            .find_one({"_id": doc["project_id"]}, projection={"public_demo": 1})
        )
        return bool(project and project.get("public_demo") is True)

    async def _connection(self, doc: dict[str, Any], dest: dict[str, Any]) -> dict[str, Any] | None:
        if not dest.get("connection_id"):
            return None
        return await (
            self._mongo.org(OrgScope.of_row(doc))
            .coll("connections")
            .find_one({"_id": dest["connection_id"]}, reveal=CONNECTION_SECRETS)
        )

    async def _draft(self, views: Any, row: dict[str, Any], last_try: bool) -> TicketDraft:
        """A model failure that may pass is retried with the delivery's backoff; the last try keeps the fallback."""
        return await ensure_draft(
            views,
            row,
            self._tickets,
            self._client,
            last_try=last_try,
            on_new=lambda draft: notifications.report_ready(self._services, row, draft),
            mongo=self._mongo,
        )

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
        await notifications.delivery_failed(self._services, doc, message)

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
        room = {"_id": dest["_id"], "rate.window": window, "rate.count": {"$lt": limit}}
        same = await coll.update_one(room, {"$inc": {"rate.count": 1}})
        if same.matched:
            return True
        fresh = await coll.update_one(
            {"_id": dest["_id"], "rate.window": {"$ne": window}},
            {"$set": {"rate": {"window": window, "count": 1}}},
        )
        if fresh.matched:
            return True
        # Another send opened this minute between the two updates: count this one in it, if there is room.
        again = await coll.update_one(room, {"$inc": {"rate.count": 1}})
        return again.matched > 0

    async def _fail(
        self, views: Any, doc: dict[str, Any], dest: dict[str, Any], exc: TicketError, latency: int
    ) -> None:
        now = self._clock.now()
        attempts = doc["attempts"]
        dead = (
            exc.final
            or attempts >= doc["max_attempts"]
            or (not exc.retryable and attempts >= PERMANENT_ATTEMPTS)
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
        if dead:
            await notifications.delivery_failed(self._services, doc, message)
        if isinstance(exc, SummaryUnavailable):  # the model's outage, not the destination's
            if dead:
                await self._ticket_failed(views, doc, message)
            return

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
            await usage.record_in(tx, scope, "delivery.created", doc["_id"], at=now)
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
