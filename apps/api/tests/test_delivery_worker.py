"""
The delivery worker (app/integrations/worker.py) past its happy path: a delivery with nowhere to go, the circuit and
the rate limit, failures that are not the destination's, lost leases, the ticket.created fan-out and the claim
loop itself (start, stop and its grace, a failed claim, a crashed job, the heartbeat). The queue's corners
(app/integrations/queue.py) and the process entry point (app/worker/__main__.py) are here too.

The database is real. HTTP is an httpx.MockTransport, and `never` fails the test if anything is sent.
"""

import asyncio
import json
import logging
import signal
import sys
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from mongo_harness import RunningMongo
from pymongo import AsyncMongoClient
from tenancy_kit import ManualClock, World

from app import logs
from app.integrations import connections, manage, queue, webhook
from app.integrations import worker as worker_mod
from app.integrations.destinations import RATE_PER_MINUTE, seal, storable
from app.integrations.queue import Queue, event_id, new_delivery, wants
from app.integrations.worker import DeliveryWorker
from app.mail import jobs as mail_jobs
from app.state import Services
from app.tenancy.dashboard_auth import Actor, org_access
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import OrgScope, ProjectScope
from app.worker import __main__ as entry
from app.worker.summarize import SummaryUnavailable

# --- helpers (the same shapes as tests/test_integrations.py) ----------------------------------------


async def public(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def never(request: httpx.Request) -> httpx.Response:
    pytest.fail(f"nothing should have been sent, but {request.method} {request.url} was")


def _scope(world: World) -> ProjectScope:
    return ProjectScope(world.a.org_id, world.a.project_id)


async def _connection(services: Services, world: World, kind: str, **extra: Any) -> dict:
    """An org-level connection to Linear or GitHub, sealed the way the API seals it."""
    now = services.clock.now()
    row: dict[str, Any] = {
        "_id": new_id("con"),
        "org_id": world.a.org_id,
        "kind": kind,
        "auth": {"linear": "api_key", "github": "pat"}[kind],
        "status": "active",
        "account": {"id": "acct-1", "name": "test"},
        "config": {},
        "health": {},
        "created_at": now,
        "updated_at": now,
        **extra,
    }
    if row["auth"] != "app":
        row["secret_enc"] = seal(services.secrets, row, "token", f"{kind}-secret-value")
    stored = {k: v for k, v in row.items() if k != "org_id"}
    await services.mongo.org(OrgScope(world.a.org_id)).coll("connections").insert_one(stored)
    return row


async def _destination(
    services: Services, world: World, kind: str, connection: dict | None = None, **config: Any
) -> dict:
    """A destination of world.a's first project. A Linear or GitHub one sends through `connection` (made if not given)."""
    scope = _scope(world)
    now = services.clock.now()
    row: dict[str, Any] = {
        "_id": new_id("dst"),
        "org_id": scope.org_id,
        "project_id": scope.project_id,
        "kind": kind,
        "status": "active",
        "auth": {"linear": "api_key", "github": "pat", "webhook": "secret"}[kind],
        "account": {"name": "test"},
        "config": config,
        "health": {"failures": 0},
        "created_at": now,
        "updated_at": now,
    }
    if kind == "webhook":
        row["secret_enc"] = seal(services.secrets, row, "webhook", "webhook-secret-value")
    else:
        conn = connection or await _connection(services, world, kind)
        row["connection_id"] = conn["_id"]
        row["auth"] = conn["auth"]
    await services.mongo.project(scope).coll("destinations").insert_one(storable(row))
    return row


async def _hook(
    services: Services,
    world: World,
    path: str = "/in",
    events: tuple[str, ...] = ("session.completed",),
) -> dict:
    return await _destination(
        services, world, "webhook", url=f"https://hooks.example{path}", events=list(events)
    )


async def _ended_session(services: Services, world: World) -> str:
    """A session that said something and ended: one delivery is queued per destination that wants it."""
    store = MongoSessions(services.mongo, _scope(world), services.clock.now(), 600)
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url="https://shop.example/cart",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
    )
    transcript = [{"role": "user", "text": "The pay button does nothing", "at": 1}]
    assert await store.end(session_id, transcript=transcript, context=None, usage=None)
    return session_id


def _worker(services: Services, handler: Any, owner: str = "w1", **kw: Any) -> DeliveryWorker:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return DeliveryWorker(services, client=client, owner=owner, resolve=public, **kw)


async def _deliveries(world: World, **filter_: Any) -> list[dict]:
    return await world.raw["deliveries"].find(filter_).to_list(None)


async def _row(world: World, delivery_id: str) -> dict:
    return await world.raw["deliveries"].find_one({"_id": delivery_id})


def _linear() -> tuple[Callable[[httpx.Request], httpx.Response], dict[str, dict]]:
    """A Linear that keeps its issues: creating one id twice is refused, as Linear does, and found by lookup."""
    issues: dict[str, dict] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "issueCreate" in body["query"]:
            issue_id = body["variables"]["input"]["id"]
            if issue_id in issues:
                return httpx.Response(200, json={"errors": [{"message": "Entity already exists"}]})
            n = len(issues) + 1
            issues[issue_id] = {
                "id": issue_id,
                "identifier": f"ENG-{n}",
                "url": f"https://linear.app/acme/issue/ENG-{n}",
            }
            payload = {"issueCreate": {"success": True, "issue": issues[issue_id]}}
            return httpx.Response(200, json={"data": payload})
        issue = issues.get(body["variables"]["id"])
        if issue is None:
            return httpx.Response(200, json={"errors": [{"message": "Entity not found"}]})
        return httpx.Response(200, json={"data": {"issue": issue}})

    return handler, issues


async def _until(check: Callable[[], Awaitable[bool]], timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not await check():
        if loop.time() > deadline:
            pytest.fail("timed out waiting for the worker")
        await asyncio.sleep(0.01)


def _status_is(world: World, delivery_id: str | None, status: str, **filter_: Any) -> Any:
    async def check() -> bool:
        query = {"_id": delivery_id} if delivery_id else filter_
        row = await world.raw["deliveries"].find_one(query)
        return row is not None and row["status"] == status

    return check


async def _shut(worker: DeliveryWorker) -> None:
    """Cancel whatever a test (or a stop() that did not finish) left running, so no task outlives the test."""
    tasks = [t for t in (worker._loop_task, *worker._running.values()) if t and not t.done()]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@pytest.fixture
def fast_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """The claim loop naps 0.5 to 5 seconds when there is nothing to do; here milliseconds, so tests wait on work."""
    monkeypatch.setattr(worker_mod, "IDLE_MIN", 0.01)
    monkeypatch.setattr(worker_mod, "IDLE_MAX", 0.02)


# --- a delivery with nowhere to go ------------------------------------------------------------------


async def test_a_delivery_whose_destination_was_removed_is_cancelled_and_dated_for_expiry(
    services: Services, world: World, clock: ManualClock
) -> None:
    dest = await _hook(services, world)
    session_id = await _ended_session(services, world)
    await world.raw["destinations"].delete_one({"_id": dest["_id"]})  # removed while it waited
    clock.advance(seconds=5)

    assert await _worker(services, never).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    # The TTL index expires settled rows by `done_at`: without a date the row would be kept for ever.
    assert row["status"] == "cancelled" and row["done_at"] == clock.now()
    assert row["lease_owner"] is None and row["lease_until"] is None


async def _ticket(world: World, session_id: str) -> str | None:
    row = await world.raw["sessions"].find_one({"_id": session_id})
    return row.get("ticket_status")


async def test_a_ticket_left_with_no_tracker_to_draft_it_does_not_read_pending_for_ever(
    services: Services, world: World
) -> None:
    """Pending means a tracker delivery is on its way. Once none is, the page offers the trackers there are now."""
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    access = await org_access(services, actor, world.a.org_id, "admin")

    removed = await _destination(services, world, "linear")
    by_hand = await _ended_session(services, world)
    assert await _ticket(world, by_hand) == "pending"
    await manage.remove(services, actor, access, world.a.project_id, removed["_id"])
    assert await _ticket(world, by_hand) == "skipped"

    conn = await _connection(services, world, "linear")
    await _destination(services, world, "linear", conn)
    disconnected = await _ended_session(services, world)
    async with httpx.AsyncClient(transport=httpx.MockTransport(never)) as http:
        await connections.disconnect(services, actor, access, conn["_id"], http)
    assert await _ticket(world, disconnected) == "skipped"

    vanished = await _destination(services, world, "linear")
    gone = await _ended_session(services, world)
    await world.raw["destinations"].delete_one({"_id": vanished["_id"]})
    assert await _worker(services, never).run_once()
    assert await _ticket(world, gone) == "skipped"

    # Another tracker still has the ticket on its way: it stays pending.
    one, other = (
        await _destination(services, world, "linear"),
        await _destination(services, world, "github"),
    )
    both = await _ended_session(services, world)
    await manage.remove(services, actor, access, world.a.project_id, one["_id"])
    assert await _ticket(world, both) == "pending"
    assert other


async def _stopped(world: World, dest: dict) -> None:
    await world.raw["destinations"].update_one({"_id": dest["_id"]}, {"$set": {"status": "error"}})


async def _unlinked(world: World, dest: dict) -> None:
    await world.raw["destinations"].update_one(
        {"_id": dest["_id"]}, {"$unset": {"connection_id": ""}}
    )


async def _connection_gone(world: World, dest: dict) -> None:
    await world.raw["connections"].delete_one({"_id": dest["connection_id"]})


async def _connection_refused(world: World, dest: dict) -> None:
    await world.raw["connections"].update_one(
        {"_id": dest["connection_id"]}, {"$set": {"status": "error"}}
    )


@pytest.mark.parametrize(
    ("kind", "breaks", "message"),
    [
        ("linear", _stopped, "destination is not connected"),
        ("linear", _unlinked, "destination is not connected to an account"),
        ("github", _connection_gone, "destination is not connected to an account"),
        ("linear", _connection_refused, "the linear connection needs to be reconnected"),
        ("github", _connection_refused, "the github connection needs to be reconnected"),
    ],
    ids=[
        "destination-not-active",
        "no-connection",
        "connection-deleted",
        "linear-refused",
        "github-refused",
    ],
)
async def test_a_tracker_delivery_with_nowhere_to_go_is_dead_at_once_and_fails_the_ticket(
    services: Services,
    world: World,
    clock: ManualClock,
    kind: str,
    breaks: Callable[[World, dict], Awaitable[None]],
    message: str,
) -> None:
    config = {"team_id": "team-1"} if kind == "linear" else {"repo": "acme/shop"}
    dest = await _destination(services, world, kind, **config)
    session_id = await _ended_session(services, world)
    await breaks(world, dest)

    assert await _worker(services, never).run_once()  # nothing is sent, and no model is asked
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["last_error"], row["done_at"]) == ("dead", message, clock.now())
    assert row["lease_owner"] is None
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert (session["ticket_status"], session["ticket_error"]) == ("failed", message)
    assert session.get("ticket_draft") is None


async def test_a_webhook_with_nowhere_to_go_is_dead_and_leaves_the_ticket_alone(
    services: Services, world: World
) -> None:
    dest = await _hook(services, world)
    session_id = await _ended_session(services, world)
    await _stopped(world, dest)

    assert await _worker(services, never).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["last_error"]) == ("dead", "destination is not connected")
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert session["ticket_status"] == "skipped" and session.get("ticket_error") is None


# --- the circuit and the rate limit: waiting is not an attempt ---------------------------------------


async def test_a_delivery_claimed_while_its_circuit_is_open_waits_for_it_without_spending_an_attempt(
    services: Services, world: World, clock: ManualClock
) -> None:
    dest = await _hook(services, world)
    session_id = await _ended_session(services, world)  # queued before the circuit opened: due now
    open_until = clock.now() + timedelta(minutes=5)
    await world.raw["destinations"].update_one(
        {"_id": dest["_id"]}, {"$set": {"health.failures": 5, "health.open_until": open_until}}
    )

    assert await _worker(services, never).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["attempts"], row["next_attempt_at"]) == ("pending", 0, open_until)
    assert row["lease_owner"] is None

    clock.set(open_until + timedelta(seconds=1))
    sent: list[httpx.Request] = []
    assert await _worker(services, lambda r: sent.append(r) or httpx.Response(204)).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["attempts"], len(sent)) == ("succeeded", 1, 1)
    health = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["health"]
    assert health["failures"] == 0 and health["open_until"] is None and health["last_ok_at"]


async def test_over_its_rate_a_delivery_waits_for_the_next_minute_without_spending_an_attempt(
    services: Services, world: World, clock: ManualClock
) -> None:
    clock.set(datetime(2040, 1, 15, 12, 0, 30, tzinfo=UTC))
    limit = RATE_PER_MINUTE["webhook"]
    dest = await _hook(services, world)
    first = await _ended_session(services, world)
    await world.raw["destinations"].update_one(
        {"_id": dest["_id"]}, {"$set": {"rate": {"window": "204001151200", "count": limit}}}
    )

    assert await _worker(services, never).run_once()
    [row] = await _deliveries(world, session_id=first)
    next_minute = datetime(2040, 1, 15, 12, 1, tzinfo=UTC)
    assert (row["status"], row["attempts"], row["next_attempt_at"]) == ("pending", 0, next_minute)

    # The next minute is a new window: the count starts again, and each send in it counts.
    clock.set(next_minute)
    second = await _ended_session(services, world)
    sent: list[httpx.Request] = []
    worker = _worker(services, lambda r: sent.append(r) or httpx.Response(204))
    assert await worker.run_once() and await worker.run_once()
    assert not await worker.run_once()
    for session_id in (first, second):
        [row] = await _deliveries(world, session_id=session_id)
        assert (row["status"], row["attempts"]) == ("succeeded", 1)
    assert len(sent) == 2
    rate = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["rate"]
    assert rate == {"window": "204001151201", "count": 2}


async def test_two_sends_that_open_a_new_minute_together_are_both_let_through(
    services: Services, world: World, clock: ManualClock
) -> None:
    """
    At a minute boundary every send finds last minute's window. Two at once (two workers, or two slots of one)
    both try to open the new one; the one that loses must count itself in the window the other opened, not wait
    a minute with the window nearly empty.
    """
    dest = await _hook(services, world)
    await world.raw["destinations"].update_one(
        {"_id": dest["_id"]}, {"$set": {"rate": {"window": "204001151159", "count": 7}}}
    )
    views = services.mongo.project(_scope(world))
    worker = _worker(services, never)

    class Racing:
        """The destinations collection, where another send opens the new minute right after our first look."""

        def __init__(self) -> None:
            self.raced = False

        def coll(self, name: str) -> Any:
            return self

        async def update_one(self, *args: Any, **kwargs: Any) -> Any:
            result = await views.coll("destinations").update_one(*args, **kwargs)
            if not self.raced:
                self.raced = True
                assert await worker._take_rate(views, dest, clock.now())  # the other send
            return result

    assert await worker._take_rate(Racing(), dest, clock.now())
    rate = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["rate"]
    assert rate == {"window": "204001151200", "count": 2}


# --- failures that are not the endpoint's answer ----------------------------------------------------


async def test_an_unexpected_error_while_sending_is_a_retryable_internal_error_that_hides_its_text(
    services: Services, world: World, clock: ManualClock, caplog: pytest.LogCaptureFixture
) -> None:
    dest = await _hook(services, world)
    session_id = await _ended_session(services, world)

    def broken(_request: httpx.Request) -> httpx.Response:
        raise RuntimeError("token=s3cr3t leaked by a bug")

    caplog.set_level(logging.ERROR, logger="showbug.deliveries")
    assert await _worker(services, broken).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["last_error"]) == ("pending", "internal error: RuntimeError")
    assert row["next_attempt_at"] == clock.now() + timedelta(seconds=queue.BASE_DELAY)  # attempt 1
    health = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["health"]
    assert health["failures"] == 1 and health["last_error"] == "internal error: RuntimeError"
    assert "s3cr3t" not in json.dumps([row, health], default=str)
    [crash] = [r for r in caplog.records if r.getMessage() == f"delivery {row['_id']} crashed"]
    assert crash.exc_info is not None  # the operator still gets the traceback


async def test_a_session_deleted_before_its_delivery_ran_is_a_permanent_failure(
    services: Services, world: World, clock: ManualClock
) -> None:
    dest = await _hook(services, world)
    session_id = await _ended_session(services, world)
    await world.raw["sessions"].delete_one({"_id": session_id})
    worker = _worker(services, never)

    for attempt in range(1, queue.PERMANENT_ATTEMPTS + 1):
        assert await worker.run_once()
        [row] = await _deliveries(world, session_id=session_id)
        assert (row["attempts"], row["last_error"]) == (attempt, "the session no longer exists")
        clock.advance(hours=7)
    assert row["status"] == "dead" and row["done_at"]
    # A permanent failure is shown on the destination but never opens its circuit.
    health = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["health"]
    assert health["failures"] == 0 and health["last_error"] == "the session no longer exists"


async def test_a_github_app_connection_without_the_app_configured_here_is_retried_later(
    services: Services, world: World, clock: ManualClock
) -> None:
    """A server deployed without GITHUB_APP_ID cannot mint the installation token; a later deploy may."""
    assert services.settings.github_app_id is None
    conn = await _connection(
        services, world, "github", auth="app", config={"installation_id": "42"}
    )
    await _destination(services, world, "github", conn, repo="acme/shop")
    session_id = await _ended_session(services, world)

    assert await _worker(services, never).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "pending" and row["next_attempt_at"] > clock.now()
    assert row["last_error"] == "the GitHub App is not configured on this server"
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert session["ticket_status"] == "pending"  # not failed: it is tried again


async def test_a_worker_that_lost_its_lease_records_nothing_when_its_send_fails(
    services: Services, world: World, clock: ManualClock
) -> None:
    dest = await _hook(services, world)
    session_id = await _ended_session(services, world)
    q = Queue(services.mongo)
    taken = await q.claim("slow", clock.now())
    assert taken is not None
    clock.advance(minutes=6)  # the slow worker's lease runs out, and another takes the job
    assert (await q.claim("fast", clock.now()) or {}).get("attempts") == 2

    await _worker(services, lambda _r: httpx.Response(503), owner="slow").process(taken)
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["lease_owner"], row["attempts"]) == ("running", "fast", 2)
    assert row.get("last_error") is None
    health = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["health"]
    assert health == {"failures": 0}  # nor counted against the destination


async def test_a_model_still_down_on_the_last_attempt_fails_the_ticket_without_blaming_the_tracker(
    services: Services, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Defensive: the last attempt keeps the fallback (app/integrations/summary.py), so the model cannot fail it
    today. If it ever does, the ticket must still end failed, and the destination's health stay untouched.
    """

    async def down(*_args: Any, **_kwargs: Any) -> Any:
        raise SummaryUnavailable("the summary model answered HTTP 503")

    monkeypatch.setattr(worker_mod, "ensure_draft", down)
    dest = await _destination(services, world, "linear", team_id="team-1")
    session_id = await _ended_session(services, world)
    await world.raw["deliveries"].update_one(
        {"session_id": session_id}, {"$set": {"attempts": queue.MAX_ATTEMPTS - 1}}
    )

    assert await _worker(services, never).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["attempts"]) == ("dead", queue.MAX_ATTEMPTS)
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert session["ticket_status"] == "failed"
    assert session["ticket_error"] == "the summary model answered HTTP 503"
    health = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["health"]
    assert health == {"failures": 0}


# --- ticket.created: once per webhook, with one event id --------------------------------------------


async def _tracker_with_listeners(services: Services, world: World) -> dict[str, Any]:
    """A Linear destination and webhooks around it: two that want ticket.created (one paused), two that do not."""
    tracker = await _destination(services, world, "linear", team_id="team-1")
    wanted = await _hook(services, world, "/created", ("ticket.created",))
    paused = await _hook(services, world, "/paused", ("ticket.created",))
    await world.raw["destinations"].update_one(
        {"_id": paused["_id"]}, {"$set": {"status": "paused"}}
    )
    broken = await _hook(services, world, "/broken", ("ticket.created",))
    await _stopped(world, broken)
    session_id = await _ended_session(services, world)  # only the tracker wants session.completed
    later = await _hook(services, world, "/completed", ("session.completed",))
    return {
        "tracker": tracker,
        "wanted": wanted,
        "paused": paused,
        "broken": broken,
        "later": later,
        "session_id": session_id,
    }


async def test_ticket_created_is_queued_once_per_listening_webhook_even_when_two_workers_send_the_ticket(
    services: Services, world: World, clock: ManualClock
) -> None:
    setup = await _tracker_with_listeners(services, world)
    session_id, tracker = setup["session_id"], setup["tracker"]
    linear, issues = _linear()
    q = Queue(services.mongo)
    taken = await q.claim("slow", clock.now())
    assert taken is not None and taken["destination_id"] == tracker["_id"]
    clock.advance(minutes=6)  # the slow worker's lease runs out

    assert await _worker(services, linear, owner="fast").run_once()  # makes the issue
    await _worker(services, linear, owner="slow").process(taken)  # finds it again, but owns nothing
    assert len(issues) == 1

    events = await _deliveries(world, session_id=session_id, event="ticket.created")
    assert sorted(e["destination_id"] for e in events) == sorted(
        [setup["wanted"]["_id"], setup["paused"]["_id"]]
    )
    stable = event_id(session_id, "ticket.created", tracker["_id"])
    for event in events:
        assert event["event_id"] == stable and event["status"] == "pending"
        assert (
            event["key"]
            == f"{event['destination_id']}:{session_id}:ticket.created:{tracker['_id']}"
        )
        assert event["data"] == {
            "provider": "linear",
            "external_id": "ENG-1",
            "url": "https://linear.app/acme/issue/ENG-1",
        }
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert (session["ticket_status"], session["ticket_external_id"]) == ("created", "ENG-1")
    assert session["ticket_url"] == "https://linear.app/acme/issue/ENG-1"


async def test_a_listener_gets_ticket_created_with_the_same_event_id_on_every_try(
    services: Services, world: World, clock: ManualClock
) -> None:
    setup = await _tracker_with_listeners(services, world)
    session_id = setup["session_id"]
    linear, _issues = _linear()
    seen: list[httpx.Request] = []
    answers = [httpx.Response(500), httpx.Response(200)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.linear.app":
            return linear(request)
        seen.append(request)
        assert request.url.path == "/created", "only the active listener is sent anything"
        return answers.pop(0)

    worker = _worker(services, handler)
    while await worker.run_once():  # the ticket, then its events: the paused one is put back
        pass
    clock.advance(hours=7)
    while await worker.run_once():
        pass

    first, second = seen
    stable = event_id(session_id, "ticket.created", setup["tracker"]["_id"])
    assert first.headers["Showbug-Event-Id"] == second.headers["Showbug-Event-Id"] == stable
    body = json.loads(second.content)
    assert (body["id"], body["type"]) == (stable, "ticket.created")
    assert body["data"] == {
        "session_id": session_id,
        "project_id": world.a.project_id,
        "org_id": world.a.org_id,
        "ticket": {
            "provider": "linear",
            "external_id": "ENG-1",
            "url": "https://linear.app/acme/issue/ENG-1",
        },
    }
    assert webhook.verify(
        second.headers["Showbug-Signature"], "webhook-secret-value", second.content
    )
    [paused] = await _deliveries(world, destination_id=setup["paused"]["_id"])
    assert (paused["status"], paused["attempts"]) == ("pending", 0)  # held, not tried


async def test_once_the_rotation_overlap_is_over_only_the_new_secret_signs(
    services: Services, world: World, clock: ManualClock
) -> None:
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    access = await org_access(services, actor, world.a.org_id, "admin")
    made = await manage.create_webhook(
        services,
        actor,
        access,
        world.a.project_id,
        {"url": "https://hooks.example/in"},
        resolve=public,
    )
    rotated = await manage.rotate_secret(
        services, actor, access, world.a.project_id, made["destination"]["id"]
    )
    clock.advance(hours=24, seconds=1)
    await _ended_session(services, world)
    seen: list[httpx.Request] = []
    assert await _worker(services, lambda r: seen.append(r) or httpx.Response(204)).run_once()

    [request] = seen
    header = request.headers["Showbug-Signature"]
    assert header.count("v1=") == 1
    assert webhook.verify(header, rotated["secret"], request.content)
    assert not webhook.verify(header, made["secret"], request.content)


# --- the claim loop ---------------------------------------------------------------------------------


async def test_starting_twice_runs_one_claim_loop_and_stopping_a_stopped_worker_is_harmless(
    services: Services, world: World
) -> None:
    worker = _worker(services, never)
    await worker.stop()  # never started: nothing to stop, nothing written
    assert worker._loop_task is None
    await worker.start()
    loop_task = worker._loop_task
    try:
        await worker.start()
        assert worker._loop_task is loop_task
        claims = [t for t in asyncio.all_tasks() if t.get_name() == "delivery-claims"]
        assert claims == [loop_task]
    finally:
        await worker.stop(grace=0.1)
        await _shut(worker)
    assert worker._loop_task is None and loop_task is not None and loop_task.done()
    await worker.stop()


async def test_a_running_worker_sends_what_is_due_and_keeps_touching_its_heartbeat(
    services: Services, world: World, tmp_path: Path, fast_loop: None
) -> None:
    await _hook(services, world)
    session_id = await _ended_session(services, world)
    alive = tmp_path / "alive"
    worker = _worker(services, lambda _r: httpx.Response(204), heartbeat=str(alive))

    async def touched_since(when: float) -> bool:
        stat = await asyncio.to_thread(lambda: alive.stat() if alive.exists() else None)
        return stat is not None and stat.st_mtime_ns > when

    await worker.start()
    try:
        await _until(_status_is(world, None, "succeeded", session_id=session_id))
        await _until(lambda: touched_since(0))
        first = (await asyncio.to_thread(alive.stat)).st_mtime_ns
        await _until(lambda: touched_since(first))  # every turn of the loop, also when idle
    finally:
        await worker.stop(grace=0.1)
        await _shut(worker)


async def test_a_claim_that_fails_is_logged_and_the_loop_carries_on(
    services: Services, world: World, caplog: pytest.LogCaptureFixture, fast_loop: None
) -> None:
    await _hook(services, world)
    session_id = await _ended_session(services, world)
    worker = _worker(services, lambda _r: httpx.Response(204))
    real_claim = worker._claim
    failures = [RuntimeError("not primary")]

    async def flaky() -> Any:
        if failures:
            raise failures.pop()
        return await real_claim()

    worker._claim = flaky  # type: ignore[method-assign]
    caplog.set_level(logging.ERROR, logger="showbug.deliveries")
    await worker.start()
    try:
        await _until(_status_is(world, None, "succeeded", session_id=session_id))
    finally:
        await worker.stop(grace=0.1)
        await _shut(worker)
    [failed] = [r for r in caplog.records if r.getMessage() == "claim failed"]
    assert failed.exc_info is not None and "not primary" in str(failed.exc_info[1])


async def test_a_job_that_crashes_is_logged_and_its_slot_is_freed_for_the_next(
    services: Services, world: World, caplog: pytest.LogCaptureFixture, fast_loop: None
) -> None:
    await _hook(services, world)
    await _ended_session(services, world)
    await _ended_session(services, world)
    worker = _worker(services, lambda _r: httpx.Response(204), concurrency=1)
    real_process = worker.process
    crashed: list[str] = []

    async def crash_once(doc: dict[str, Any]) -> None:
        if not crashed:
            crashed.append(doc["_id"])
            raise RuntimeError("a bug in the worker")
        await real_process(doc)

    worker.process = crash_once  # type: ignore[method-assign]
    caplog.set_level(logging.ERROR, logger="showbug.deliveries")
    await worker.start()
    try:
        await _until(_status_is(world, None, "succeeded", _id={"$nin": crashed}))
    finally:
        await worker.stop(grace=0.1)
        await _shut(worker)
    [record] = [r for r in caplog.records if r.getMessage() == f"job crashed: {crashed[0]}"]
    assert record.exc_info is not None
    # The crashed job's row keeps its lease until it runs out; then it is claimed again.
    assert (await _row(world, crashed[0]))["status"] == "running"


async def _invite_job(services: Services, world: World) -> dict[str, Any]:
    invite = await world.raw["invites"].find_one({"org_id": world.a.org_id})
    job = mail_jobs.invite_job(
        services.secrets,
        world.a.org_id,
        invite,
        "invite-token",
        org="Alpha",
        inviter=world.a.email,
        now=services.clock.now(),
    )
    await services.mongo.org(OrgScope(world.a.org_id)).coll("email_jobs").insert_one(job)
    return job


async def test_stop_lets_jobs_finish_for_its_grace_then_cancels_the_rest_and_hands_their_leases_back(
    services: Services,
    world: World,
    clock: ManualClock,
    email: Any,
    caplog: pytest.LogCaptureFixture,
    fast_loop: None,
) -> None:
    await _hook(services, world, "/hangs")
    await _hook(services, world, "/finishes")
    session_id = await _ended_session(services, world)
    job = await _invite_job(services, world)
    entered = {"/hangs": asyncio.Event(), "/finishes": asyncio.Event(), "mail": asyncio.Event()}
    finish = asyncio.Event()

    async def receiver(request: httpx.Request) -> httpx.Response:
        entered[request.url.path].set()
        if request.url.path == "/finishes":
            await finish.wait()
        else:
            await asyncio.Event().wait()  # never answers
        return httpx.Response(204)

    async def hanging_send(_message: Any) -> str:
        entered["mail"].set()
        await asyncio.Event().wait()
        return "never"

    email.send = hanging_send
    caplog.set_level(logging.WARNING, logger="showbug.deliveries")
    worker = _worker(services, receiver, concurrency=3)
    await worker.start()
    try:
        await asyncio.wait_for(asyncio.gather(*(e.wait() for e in entered.values())), 5)
        asyncio.get_running_loop().call_later(0.05, finish.set)  # this one ends inside the grace
        await asyncio.wait_for(worker.stop(grace=0.5), 3)
    finally:
        await _shut(worker)

    hooks = {
        d["_id"]: d["config"]["url"].rsplit("/", 1)[1]
        for d in await world.raw["destinations"].find({"kind": "webhook"}).to_list(None)
    }
    outcome = {
        hooks[r["destination_id"]]: r for r in await _deliveries(world, session_id=session_id)
    }
    assert outcome["finishes"]["status"] == "succeeded"
    hung = outcome["hangs"]
    assert (hung["status"], hung["lease_owner"], hung["lease_until"]) == ("pending", None, None)
    assert hung["next_attempt_at"] == clock.now()  # due again at once, for the next worker
    mail = await world.raw["email_jobs"].find_one({"_id": job["_id"]})
    assert (mail["status"], mail["lease_owner"], mail["next_attempt_at"]) == (
        "pending",
        None,
        clock.now(),
    )
    assert mail["token_enc"]  # it still has its link to send
    [released] = [r for r in caplog.records if "released leases on shutdown" in r.getMessage()]
    assert json.loads(released.getMessage())["count"] == 2


async def test_stop_waits_for_a_job_that_finishes_within_its_grace_and_hands_nothing_back(
    services: Services, world: World, caplog: pytest.LogCaptureFixture, fast_loop: None
) -> None:
    await _hook(services, world)
    session_id = await _ended_session(services, world)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def receiver(_request: httpx.Request) -> httpx.Response:
        entered.set()
        await finish.wait()
        return httpx.Response(204)

    caplog.set_level(logging.WARNING, logger="showbug.deliveries")
    worker = _worker(services, receiver)
    await worker.start()
    try:
        await asyncio.wait_for(entered.wait(), 5)
        asyncio.get_running_loop().call_later(0.05, finish.set)
        await asyncio.wait_for(worker.stop(grace=2), 3)
    finally:
        await _shut(worker)
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["lease_owner"]) == ("succeeded", None)
    assert not [r for r in caplog.records if "released leases" in r.getMessage()]


async def test_stop_keeps_to_its_grace_even_when_every_slot_is_busy(
    services: Services, world: World, clock: ManualClock, fast_loop: None
) -> None:
    """
    With every slot taken the loop waits for one to free up. stop() must not wait for that before its grace
    begins: the container is killed 30 seconds after SIGTERM (infra/aws/server/deploy.sh), and a lease that is
    not handed back holds its job for 5 minutes.
    """
    await _hook(services, world)
    session_id = await _ended_session(services, world)
    entered = asyncio.Event()

    async def hangs(_request: httpx.Request) -> httpx.Response:
        entered.set()
        await asyncio.Event().wait()
        return httpx.Response(204)

    worker = _worker(services, hangs, concurrency=1)
    await worker.start()
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.sleep(0.05)  # the loop is back at its slot, waiting
        await asyncio.wait_for(worker.stop(grace=0.05), 2)
    finally:
        await _shut(worker)
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row["lease_owner"], row["next_attempt_at"]) == (
        "pending",
        None,
        clock.now(),
    )


async def test_a_heartbeat_that_cannot_be_written_is_reported_and_the_worker_keeps_working(
    services: Services,
    world: World,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    fast_loop: None,
) -> None:
    """
    The heartbeat only tells the host the loop is alive. A path that cannot be written (a WORKER_HEARTBEAT in a
    directory that does not exist) must be logged, not end the loop silently with a claimed job in hand.
    """
    await _hook(services, world)
    first = await _ended_session(services, world)
    heartbeat = tmp_path / "missing" / "alive"
    worker = _worker(services, lambda _r: httpx.Response(204), heartbeat=str(heartbeat))
    caplog.set_level(logging.WARNING, logger="showbug.deliveries")
    await worker.start()
    try:
        await _until(_status_is(world, None, "succeeded", session_id=first), timeout=2)
        second = await _ended_session(services, world)
        worker.wake()
        await _until(_status_is(world, None, "succeeded", session_id=second), timeout=2)
        assert worker._loop_task is not None and not worker._loop_task.done()
    finally:
        await worker.stop(grace=0.1)
        await _shut(worker)

    def warnings() -> list[str]:
        return [r.getMessage() for r in caplog.records if "heartbeat not written" in r.getMessage()]

    [warned] = warnings()  # once, not on every turn of the loop
    assert json.loads(warned)["path"] == str(heartbeat)

    # Once the path can be written again the heartbeat resumes, and a later failure is reported again.
    await asyncio.to_thread(heartbeat.parent.mkdir)
    await worker._beat()
    assert await asyncio.to_thread(heartbeat.exists)
    await asyncio.to_thread(lambda: (heartbeat.unlink(), heartbeat.parent.rmdir()))
    await worker._beat()
    await worker._beat()
    assert len(warnings()) == 2


async def test_a_nap_ends_at_once_when_woken_and_otherwise_when_it_runs_out(
    services: Services,
) -> None:
    worker = _worker(services, never)
    loop = asyncio.get_running_loop()

    started = loop.time()
    await worker._nap(0.02)  # nobody wakes it
    assert loop.time() - started >= 0.02

    nap = asyncio.create_task(worker._nap(30))
    await asyncio.sleep(0.01)
    worker.wake()
    await asyncio.wait_for(nap, 1)

    worker.wake()  # a wake while nobody naps is kept for the next nap, which ends at once
    await asyncio.wait_for(worker._nap(30), 1)
    started = loop.time()
    await worker._nap(0.02)  # and is then used up
    assert loop.time() - started >= 0.02


# --- invite emails, claimed by the same loop --------------------------------------------------------


async def test_an_invite_email_whose_sealed_link_cannot_be_opened_fails_at_once(
    services: Services, world: World, email: Any
) -> None:
    invite = await world.raw["invites"].find_one({"org_id": world.a.org_id})
    job = mail_jobs.invite_job(
        services.secrets,
        world.a.org_id,
        invite,
        "invite-token",
        org="Alpha",
        inviter=world.a.email,
        now=services.clock.now(),
    )
    job["_id"] = new_id("eml")  # the link was sealed for another job: it is bound to that one
    await services.mongo.org(OrgScope(world.a.org_id)).coll("email_jobs").insert_one(job)

    assert await _worker(services, never).run_once()
    row = await world.raw["email_jobs"].find_one({"_id": job["_id"]})
    assert (row["status"], row["last_error"], row["attempts"]) == (
        "dead",
        "link cannot be opened",
        1,
    )
    assert "token_enc" not in row and not email.sent
    invite = await world.raw["invites"].find_one({"_id": invite["_id"]})
    assert invite["email_status"] == "failed"  # shown on the invite, so it can be sent again


async def test_an_invite_email_whose_lease_ran_out_while_sending_is_left_to_the_new_holder(
    services: Services, world: World, clock: ManualClock, email: Any
) -> None:
    job = await _invite_job(services, world)
    before = await world.raw["invites"].find_one({"_id": job["invite_id"]})
    mail = Queue(services.mongo, "email_queue", "email_jobs", max_attempts=None)

    async def slow_send(_message: Any) -> str:
        clock.advance(minutes=6)  # the send outlives the lease, and another worker takes the job
        assert (await mail.claim("fast", clock.now()) or {}).get("_id") == job["_id"]
        return "msg-1"

    email.send = slow_send
    assert await _worker(services, never, owner="slow").run_once()
    row = await world.raw["email_jobs"].find_one({"_id": job["_id"]})
    assert (row["status"], row["lease_owner"], row["attempts"]) == ("running", "fast", 2)
    assert row["token_enc"]  # the worker that holds it now still has the link
    after = await world.raw["invites"].find_one({"_id": job["invite_id"]})
    assert after.get("email_status") == before.get("email_status")


# --- one draft for every destination ----------------------------------------------------------------


async def test_a_session_is_summarised_once_for_all_its_destinations_and_their_retries(
    services: Services, world: World, clock: ManualClock
) -> None:
    """The model is paid for once: the first delivery stores the draft, and every other one and every retry uses it."""
    services = replace(services, settings=replace(services.settings, openai_api_key="sk-test"))
    await _destination(services, world, "linear", team_id="team-1")
    await _hook(services, world)
    session_id = await _ended_session(services, world)
    linear, issues = _linear()
    asked: list[httpx.Request] = []
    titles: list[str] = []
    hook_answers = [httpx.Response(500), httpx.Response(204)]
    report = {
        "title": "Pay button does nothing",
        "summary": "Clicking Pay in the cart does nothing.",
        "repro_steps": ["Open the cart", "Click Pay"],
        "severity": "high",
        "area": "checkout",
        "expected": "The payment starts",
        "actual": "Nothing happens",
        "frequency": "always",
        "confidence": "high",
        "missing_info": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            asked.append(request)
            answer = {"choices": [{"message": {"content": json.dumps(report)}}]}
            return httpx.Response(200, json=answer)
        if request.url.host == "api.linear.app":
            body = json.loads(request.content)
            if "issueCreate" in body["query"]:
                titles.append(body["variables"]["input"]["title"])
            return linear(request)
        titles.append(json.loads(request.content)["data"]["report"]["title"])
        return hook_answers.pop(0)

    worker = _worker(services, handler)
    while await worker.run_once():
        pass
    clock.advance(hours=1)  # the webhook's retry is due
    while await worker.run_once():
        pass

    assert len(asked) == 1 and len(issues) == 1
    assert titles == [report["title"]] * 3  # the issue, and both tries of the webhook
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert (session["ticket_draft"]["source"], session["ticket_status"]) == ("llm", "created")


async def test_half_a_surrogate_pair_in_the_models_answer_is_mended_not_held_against_the_destination(
    services: Services, world: World
) -> None:
    """
    JSON can escape half of a surrogate pair on its own, and a model told to by a transcript will. Kept, it
    cannot be stored: every try failed as an internal error that counted towards the destination's circuit
    and paid for the model again, and the ticket was lost. It becomes U+FFFD, as it does in a request body.
    """
    services = replace(services, settings=replace(services.settings, openai_api_key="sk-test"))
    dest = await _destination(services, world, "linear", team_id="team-1")
    session_id = await _ended_session(services, world)
    half, mended = (
        chr(0xD83D),
        chr(0xFFFD),
    )  # the first half of an emoji without the second; what it becomes
    report = {
        "title": f"Pay {half} broken",
        "summary": f"Nothing{half} happens",
        "repro_steps": [f"Click {half}Pay"],
        "severity": "high",
    }
    linear, _issues = _linear()
    titles: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            content = json.dumps(report)  # escaped, as the model's JSON carries it
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
        body = json.loads(request.content)
        if "issueCreate" in body["query"]:
            titles.append(body["variables"]["input"]["title"])
        return linear(request)

    assert await _worker(services, handler).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert (row["status"], row.get("last_error")) == ("succeeded", None)
    assert titles == [f"Pay {mended} broken"]
    draft = (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_draft"]
    assert (draft["summary"], draft["repro_steps"]) == (
        f"Nothing{mended} happens",
        [f"Click {mended}Pay"],
    )
    health = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["health"]
    assert health["failures"] == 0


async def test_a_tracker_error_holding_half_a_surrogate_pair_is_recorded_mended(
    services: Services, world: World
) -> None:
    """
    A tracker's error message is kept as the delivery's last error and its destination's. One holding half a
    surrogate pair could not be written, so the delivery crashed while it recorded its failure: it stayed leased
    until the lease ran out, was tried again the same way, and its destination never heard of any of it.
    """
    dest = await _destination(services, world, "linear", team_id="team-1")
    session_id = await _ended_session(services, world)
    message = "Argument Validation Error: title " + chr(0xD83D)

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.dumps(
            {"errors": [{"message": message}]}
        )  # escaped: plain ASCII, as JSON carries it
        return httpx.Response(400, content=body, headers={"content-type": "application/json"})

    assert await _worker(services, handler).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    recorded = f"Linear error (HTTP 400): Argument Validation Error: title {chr(0xFFFD)}"
    assert (row["status"], row["attempts"], row["last_error"]) == ("pending", 1, recorded)
    assert row["lease_owner"] is None and row["lease_until"] is None
    health = (await world.raw["destinations"].find_one({"_id": dest["_id"]}))["health"]
    assert health["last_error"] == recorded


# --- the queue's corners ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kind", "events", "event", "expected"),
    [
        ("active", "webhook", ["session.completed"], "session.completed", True),
        ("paused", "webhook", ["ticket.created"], "ticket.created", True),  # held until resumed
        ("active", "webhook", ["ticket.created"], "session.completed", False),
        ("active", "webhook", None, "session.completed", False),
        ("error", "webhook", ["session.completed"], "session.completed", False),
        ("setup", "linear", None, "session.completed", False),
        ("active", "linear", None, "session.completed", True),
        ("active", "github", ["ticket.created"], "ticket.created", False),  # trackers make tickets
    ],
)
def test_which_destinations_are_sent_an_event(
    status: str, kind: str, events: list[str] | None, event: str, expected: bool
) -> None:
    destination = {"status": status, "kind": kind, "config": {"events": events}}
    assert wants(destination, event) is expected


async def test_the_mail_queue_never_sweeps_and_an_empty_release_is_free(
    services: Services, world: World, clock: ManualClock
) -> None:
    mail = Queue(services.mongo, "email_queue", "email_jobs", max_attempts=None)
    await _invite_job(services, world)
    taken = await mail.claim("w1", clock.now())
    assert taken is not None
    await world.raw["email_jobs"].update_one({"_id": taken["_id"]}, {"$set": {"attempts": 99}})
    clock.advance(hours=1)
    # A mail job has no attempt limit here: its own code marks the invite when it gives up (app/mail/jobs.py).
    assert await mail.sweep_exhausted(clock.now(), "never finished") == []
    assert (await mail.claim("w2", clock.now()) or {}).get("_id") == taken["_id"]
    assert await mail.release("w2", [], clock.now()) == 0


async def test_a_sweep_takes_at_most_its_limit_and_the_next_one_takes_the_rest(
    services: Services, world: World, clock: ManualClock
) -> None:
    dest = await _hook(services, world)
    views = services.mongo.project(_scope(world))
    for _ in range(3):
        row = new_delivery(dest, new_id("ses"), "session.completed", clock.now())
        row |= {
            "status": "running",
            "attempts": queue.MAX_ATTEMPTS,
            "lease_owner": "gone",
            "lease_until": clock.now() - timedelta(seconds=1),
        }
        await views.coll("deliveries").insert_one(row)
    q = Queue(services.mongo)
    assert len(await q.sweep_exhausted(clock.now(), "it never finished", limit=2)) == 2
    assert len(await q.sweep_exhausted(clock.now(), "it never finished", limit=2)) == 1
    assert await q.sweep_exhausted(clock.now(), "it never finished") == []
    rows = await _deliveries(world)
    assert {(r["status"], r["last_error"], r["lease_owner"]) for r in rows} == {
        ("dead", "it never finished", None)
    }
    assert all(r["done_at"] == clock.now() for r in rows)


# --- python -m app.worker ---------------------------------------------------------------------------


def _record(message: str, *args: Any, exc_info: Any = None) -> logging.LogRecord:
    return logging.LogRecord(
        "showbug.deliveries", logging.WARNING, __file__, 1, message, args or None, exc_info
    )


def test_the_worker_logs_one_json_object_per_line() -> None:
    fmt = logs.JsonFormatter()  # the worker uses the shared formatter in app/logs.py
    merged = json.loads(fmt.format(_record(json.dumps({"msg": "delivery", "outcome": "retry"}))))
    assert (merged["msg"], merged["outcome"]) == ("delivery", "retry")
    assert (merged["level"], merged["logger"]) == ("WARNING", "showbug.deliveries")
    assert merged["ts"] and "exc" not in merged

    assert (
        json.loads(fmt.format(_record("job crashed: %s", "dlv_1")))["msg"] == "job crashed: dlv_1"
    )
    for not_an_object in ("[1, 2]", "42", '"text"', "{not json"):
        assert json.loads(fmt.format(_record(not_an_object)))["msg"] == not_an_object

    try:
        raise ValueError("boom")
    except ValueError:
        failed = json.loads(
            fmt.format(_record("job crashed: %s", "dlv_2", exc_info=sys.exc_info()))
        )
    assert failed["msg"] == "job crashed: dlv_2"
    assert "Traceback" in failed["exc"] and "ValueError: boom" in failed["exc"]


def test_the_worker_process_refuses_to_start_without_a_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app_kit import make_settings

    monkeypatch.setattr(
        entry.Settings, "from_env", lambda: make_settings(tmp_path, mongodb_uri=None)
    )
    with pytest.raises(SystemExit) as refused:
        asyncio.run(entry.main())
    assert refused.value.code == "MONGODB_URI is not set"


def test_the_worker_process_runs_its_worker_until_sigterm_then_drains_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mongo_server: RunningMongo,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The process as deployed: it opens its own services, starts the loop with its heartbeat, stops on SIGTERM."""
    from app_kit import make_settings

    name = f"showbug_test_{new_id('w').split('_', 1)[1][:8].lower()}"
    alive = tmp_path / "alive"
    settings = make_settings(tmp_path, mongodb_uri=mongo_server.uri, mongodb_db=name)
    monkeypatch.setattr(entry.Settings, "from_env", lambda: settings)
    monkeypatch.setattr(entry, "HEARTBEAT", str(alive))
    caplog.set_level(logging.INFO, logger="showbug.deliveries")

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        handlers: dict[int, Callable[[], None]] = {}
        loop.add_signal_handler = lambda sig, callback, *a: handlers.__setitem__(sig, callback)  # type: ignore[method-assign]
        process = asyncio.create_task(entry.main())
        try:
            deadline = loop.time() + 30
            while not alive.exists():  # the claim loop has turned at least once
                if process.done():
                    process.result()  # raises what stopped it
                assert loop.time() < deadline, "the worker never started"
                await asyncio.sleep(0.02)
            assert set(handlers) == {signal.SIGTERM, signal.SIGINT}
            handlers[signal.SIGTERM]()
            await asyncio.wait_for(process, 30)
        finally:
            process.cancel()
            client: AsyncMongoClient[Any] = AsyncMongoClient(mongo_server.uri)
            await client.drop_database(name)
            await client.close()

    asyncio.run(scenario())
    [started] = [r for r in caplog.records if "worker started" in r.getMessage()]
    assert json.loads(started.getMessage()) == {"msg": "worker started", "concurrency": 8}
