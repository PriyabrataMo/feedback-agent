"""Destinations and the delivery queue (app/integrations): outbox, leases, retries, signing, SSRF, secrets."""

import json
import random
from datetime import timedelta
from typing import Any

import httpx
import pytest
from tenancy_kit import ManualClock, World

from app.db import DuplicateKey
from app.integrations import connections, manage, queue, webhook
from app.integrations.destinations import seal, storable
from app.integrations.queue import Queue, backoff, new_delivery
from app.integrations.ssrf import UnsafeUrl, check_url, vetted_address
from app.integrations.worker import DeliveryWorker
from app.state import Services
from app.tenancy.dashboard_auth import Actor, org_access
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import OrgScope, ProjectScope


async def public(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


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
    services: Services,
    world: World,
    kind: str,
    connection: dict | None = None,
    project_id: str | None = None,
    **config: Any,
) -> dict:
    """A project's destination. A Linear or GitHub one sends through `connection` (made if not given)."""
    scope = ProjectScope(world.a.org_id, project_id or world.a.project_id)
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


async def _ended_session(services: Services, world: World) -> str:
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


def _worker(services: Services, handler: Any, owner: str = "w1") -> DeliveryWorker:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return DeliveryWorker(services, client=client, owner=owner, resolve=public)


async def org_access_for(services: Services, world: World) -> tuple[Actor, Any]:
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    return actor, await org_access(services, actor, world.a.org_id, "admin")


async def _deliveries(world: World, **filter_: Any) -> list[dict]:
    return await world.raw["deliveries"].find(filter_).to_list(None)


# --- the outbox -----------------------------------------------------------------------------------


async def test_ending_a_session_queues_one_delivery_per_destination_in_the_same_transaction(
    services: Services, world: World
) -> None:
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    tracker = await _destination(services, world, "linear", team_id="team-1", label_ids=[])
    await _destination(
        services, world, "webhook", url="https://hooks.example/t", events=["ticket.created"]
    )
    session_id = await _ended_session(services, world)

    rows = await _deliveries(world, session_id=session_id)
    assert sorted(r["destination_id"] for r in rows) == sorted([hook["_id"], tracker["_id"]])
    assert {r["status"] for r in rows} == {"pending"}
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert session["status"] == "ended" and session["ticket_status"] == "pending"

    # Ending again changes nothing and queues nothing.
    store = MongoSessions(services.mongo, _scope(world), services.clock.now(), 600)
    assert not await store.end(session_id, transcript=[], context=None, usage=None)
    assert len(await _deliveries(world, session_id=session_id)) == 2


async def _end_with(
    services: Services, world: World, transcript: list[dict], context: dict | None
) -> str:
    store = MongoSessions(services.mongo, _scope(world), services.clock.now(), 600)
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url="https://shop.example/",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
    )
    assert await store.end(session_id, transcript=transcript, context=context, usage=None)
    return session_id


AGENT_ONLY = [{"role": "agent", "text": "Hi, what went wrong?", "at": 0}]
QUIET_CONTEXT = {
    "consoleLogs": [{"level": "log", "message": "hello"}],
    "networkRequests": [{"url": "https://shop.example/api", "status": 200}],
    "consoleErrors": [],
    "failedRequests": [],
    "clicks": [],
    "navigations": [],
}


async def test_a_session_that_reported_nothing_ends_without_a_delivery_and_says_why(
    services: Services, world: World
) -> None:
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    await _destination(services, world, "linear", team_id="team-1", label_ids=[])
    await _destination(services, world, "github", repo="acme/shop", labels=[])

    for transcript, context in (
        ([], None),
        ([], QUIET_CONTEXT),
        (AGENT_ONLY, QUIET_CONTEXT),  # the agent talking alone is not a report
        ([{"role": "user", "text": "  \n", "at": 1}], None),
    ):
        session_id = await _end_with(services, world, transcript, context)
        assert await _deliveries(world, session_id=session_id) == []
        row = await world.raw["sessions"].find_one({"_id": session_id})
        assert row["status"] == "ended" and row["ended_at"] is not None
        assert row["ticket_status"] == "skipped" and row["ticket_skip_reason"] == "empty"


async def test_anything_the_reporter_or_the_page_gave_still_queues_deliveries(
    services: Services, world: World
) -> None:
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    await _destination(services, world, "linear", team_id="team-1", label_ids=[])
    spoke = [{"role": "user", "text": "Pay does nothing", "at": 1}]
    cases = [
        (spoke, None),
        ([], {**QUIET_CONTEXT, "consoleErrors": [{"level": "error", "message": "boom"}]}),
        (
            [],
            {
                **QUIET_CONTEXT,
                "failedRequests": [{"url": "https://shop.example/pay", "status": 500}],
            },
        ),
        (AGENT_ONLY, {**QUIET_CONTEXT, "clicks": [{"selector": "button.pay"}]}),
        ([], {**QUIET_CONTEXT, "navigations": [{"to": "/cart"}]}),
    ]
    for transcript, context in cases:
        session_id = await _end_with(services, world, transcript, context)
        assert len(await _deliveries(world, session_id=session_id)) == 2
        row = await world.raw["sessions"].find_one({"_id": session_id})
        assert row["ticket_status"] == "pending" and "ticket_skip_reason" not in row


async def test_an_admin_can_still_send_an_empty_session_by_hand(
    services: Services, world: World
) -> None:
    await _destination(services, world, "linear", team_id="team-1", label_ids=[])
    session_id = await _end_with(services, world, [], None)
    assert await _deliveries(world, session_id=session_id) == []
    _, access = await org_access_for(services, world)
    session = await MongoSessions(services.mongo, _scope(world), services.clock.now(), 600).get(
        session_id
    )
    assert session is not None and session.ticket_skip_reason == "empty"

    assert await manage.retry_session(services, access, session) == 1
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["ticket_status"] == "pending" and row["ticket_skip_reason"] is None


async def test_a_failed_outbox_write_rolls_the_session_back(
    services: Services, world: World
) -> None:
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    scope = _scope(world)
    store = MongoSessions(services.mongo, scope, services.clock.now(), 600)
    session_id = new_id("ses")
    await store.create(
        id=session_id, url="", user_agent="", end_user=None, realtime_provider="mock"
    )
    clash = new_delivery(hook, session_id, "session.completed", services.clock.now())
    await services.mongo.project(scope).coll("deliveries").insert_one(clash)

    spoke = [{"role": "user", "text": "Pay does nothing", "at": 1}]
    with pytest.raises(DuplicateKey):
        await store.end(session_id, transcript=spoke, context=None, usage=None)
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert session["status"] == "active" and session.get("ended_at") is None


# --- leases ---------------------------------------------------------------------------------------


async def test_a_crashed_workers_lease_expires_and_another_worker_finishes_the_job(
    services: Services, world: World, clock: ManualClock
) -> None:
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    session_id = await _ended_session(services, world)
    seen: list[httpx.Request] = []

    def ok(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    q = Queue(services.mongo)
    taken = await q.claim("crashed", clock.now())
    assert taken is not None and taken["attempts"] == 1
    assert await q.claim("other", clock.now()) is None  # leased: nobody else may take it

    clock.advance(minutes=6)
    survivor = _worker(services, ok, owner="survivor")
    assert await survivor.run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "succeeded" and row["attempts"] == 2 and row["lease_owner"] is None
    assert len(seen) == 1

    # The crashed worker comes back late: its lease is gone, so it cannot overwrite the outcome.
    late = _worker(services, ok, owner="crashed")
    await late.process(taken)
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "succeeded"


async def test_shutdown_hands_leases_back(
    services: Services, world: World, clock: ManualClock
) -> None:
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    session_id = await _ended_session(services, world)
    q = Queue(services.mongo)
    taken = await q.claim("w1", clock.now())
    assert taken is not None
    assert await q.release("w1", [taken["_id"]], clock.now()) == 1
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "pending" and row["lease_owner"] is None


async def test_a_job_that_never_settles_is_dead_after_its_last_attempt_not_reclaimed_for_ever(
    services: Services, world: World, clock: ManualClock
) -> None:
    """A job that times out (or whose worker dies) leaves its row running; the lease runs out every 5 minutes."""
    await _destination(services, world, "linear", team_id="team-1")
    session_id = await _ended_session(services, world)
    q = Queue(services.mongo)
    for attempt in range(1, queue.MAX_ATTEMPTS + 1):
        taken = await q.claim("stuck", clock.now())
        assert taken is not None and taken["attempts"] == attempt
        clock.advance(minutes=6)  # it never settles
    assert await q.claim("stuck", clock.now()) is None  # the last attempt was the last

    worker = _worker(services, lambda r: pytest.fail("not sent"))
    # The admins' "stopped delivering" email and the session's finalize job (app/tenancy/jobs.py) are due by now
    # too; the stuck delivery is never taken again.
    for _ in range(4):
        if not await worker.run_once():
            break
    else:
        pytest.fail("the worker kept finding work")
    [job] = await world.raw["email_jobs"].find({}).to_list()
    assert job["kind"] == "delivery_failed" and job["status"] == "succeeded"
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "dead" and row["lease_owner"] is None and row["done_at"]
    assert "never finished" in row["last_error"]
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert session["ticket_status"] == "failed"


async def test_a_failed_connection_test_is_not_counted_as_a_dead_delivery(
    services: Services, world: World, clock: ManualClock
) -> None:
    dest = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    views = services.mongo.project(_scope(world))
    for test in (True, False):
        row = new_delivery(dest, new_id("ses"), "session.completed", clock.now())
        row |= {"status": "dead", "done_at": clock.now(), **({"test": True} if test else {})}
        await views.coll("deliveries").insert_one(row)
    assert (await Queue(services.mongo).stats(clock.now()))["dead"] == 1


# --- retries --------------------------------------------------------------------------------------


def test_backoff_is_full_jitter_between_30_seconds_and_6_hours() -> None:
    rng = random.Random(7)
    for attempt in range(1, 20):
        ceiling = min(6 * 3600, 30 * 2 ** (attempt - 1))
        for _ in range(50):
            assert 30 <= backoff(attempt, rng=rng) <= max(ceiling, 30)
    assert backoff(3, retry_after=120) == 120
    assert backoff(3, retry_after=10**9) == 6 * 3600


async def test_a_retryable_failure_waits_then_succeeds_and_a_429_retry_after_is_honoured(
    services: Services, world: World, clock: ManualClock
) -> None:
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    session_id = await _ended_session(services, world)
    answers = [httpx.Response(429, headers={"Retry-After": "90"}), httpx.Response(200)]
    worker = _worker(services, lambda _r: answers.pop(0))

    assert await worker.run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "pending" and row["last_code"] == 429
    assert row["next_attempt_at"] - clock.now() == timedelta(seconds=90)
    assert not await worker.run_once()  # not due yet

    clock.advance(seconds=91)
    assert await worker.run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "succeeded" and row["attempts"] == 2


async def test_a_permanent_4xx_goes_dead_and_an_admin_can_retry_it(
    services: Services, world: World, clock: ManualClock
) -> None:
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    session_id = await _ended_session(services, world)
    worker = _worker(services, lambda _r: httpx.Response(404))
    for _ in range(queue.PERMANENT_ATTEMPTS):
        assert await worker.run_once()
        clock.advance(hours=7)
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "dead" and row["attempts"] == queue.PERMANENT_ATTEMPTS

    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    access = await org_access(services, actor, world.a.org_id, "admin")
    log = await manage.deliveries(services, access, world.a.project_id, {"status": "dead"})
    assert [d["id"] for d in log["deliveries"]] == [row["_id"]]
    retried = await manage.retry_delivery(services, actor, access, world.a.project_id, row["_id"])
    assert retried["status"] == "pending" and retried["attempts"] == 0
    audit = await world.raw["audit_events"].find_one({"action": "delivery.retried"})
    assert audit is not None


# --- idempotency ----------------------------------------------------------------------------------


async def test_a_lost_linear_response_is_found_on_retry_not_created_twice(
    services: Services, world: World, clock: ManualClock
) -> None:
    await _destination(services, world, "linear", team_id="team-1", label_ids=[])
    session_id = await _ended_session(services, world)
    issues: dict[str, dict] = {}
    creates = 0

    def linear(request: httpx.Request) -> httpx.Response:
        nonlocal creates
        body = json.loads(request.content)
        if "issueCreate" in body["query"]:
            creates += 1
            issue_id = body["variables"]["input"]["id"]
            if issue_id in issues:
                return httpx.Response(200, json={"errors": [{"message": "Entity already exists"}]})
            issues[issue_id] = {
                "id": issue_id,
                "identifier": "ENG-1",
                "url": "https://linear.app/x/ENG-1",
            }
            return httpx.Response(502)  # it was created, but the answer was lost
        issue = issues.get(body["variables"]["id"])
        if issue is None:
            return httpx.Response(200, json={"errors": [{"message": "Entity not found"}]})
        return httpx.Response(200, json={"data": {"issue": issue}})

    worker = _worker(services, linear)
    assert await worker.run_once()
    clock.advance(hours=7)
    assert await worker.run_once()

    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "succeeded" and row["external_url"] == "https://linear.app/x/ENG-1"
    assert len(issues) == 1
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert session["ticket_status"] == "created" and session["ticket_draft"]


async def test_a_lost_github_response_is_found_by_its_marker_not_created_twice(
    services: Services, world: World, clock: ManualClock
) -> None:
    await _destination(services, world, "github", repo="acme/shop", labels=["bug"])
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/t", events=["ticket.created"]
    )
    session_id = await _ended_session(services, world)
    issues: list[dict] = []

    def gh(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            body = json.loads(request.content)
            issues.append(
                {
                    "number": len(issues) + 1,
                    "body": body["body"],
                    "html_url": "https://github.com/acme/shop/issues/1",
                }
            )
            return httpx.Response(502)
        return httpx.Response(200, json=issues)

    worker = _worker(services, gh)
    assert await worker.run_once()
    clock.advance(hours=7)
    assert await worker.run_once()
    assert len(issues) == 1
    [row] = await _deliveries(world, session_id=session_id, kind="github")
    assert row["status"] == "succeeded" and row["external_id"] == "acme/shop#1"

    # Success queued a ticket.created event for the webhook, in the same transaction.
    [event] = await _deliveries(world, session_id=session_id, destination_id=hook["_id"])
    assert event["event"] == "ticket.created" and event["data"]["external_id"] == "acme/shop#1"


async def test_the_github_lookup_reads_past_the_first_page_and_stops_after_ten() -> None:
    from datetime import UTC, datetime

    from app.integrations import github

    pages: list[int] = []
    ours = {"number": 150, "body": f"report\n\n{github.marker('dlv_mine')}", "html_url": "u"}

    def busy(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        pages.append(page)
        others = [{"number": i, "body": "someone else's"} for i in range(100)]
        return httpx.Response(200, json=[*others[:50], ours, *others[51:]] if page == 2 else others)

    async with httpx.AsyncClient(transport=httpx.MockTransport(busy)) as client:
        sink = github.GitHubSink(client, "token", "acme/shop", [])
        since = datetime(2040, 1, 1, tzinfo=UTC)
        found = await sink.find("dlv_mine", since)
        assert found is not None and found.external_id == "acme/shop#150" and pages == [1, 2]
        pages.clear()
        assert await sink.find("dlv_never_made", since) is None
        assert pages == list(range(1, github.LOOKUP_PAGES + 1))


async def test_a_github_delivery_retried_by_hand_looks_for_its_issue_before_making_another(
    services: Services, world: World, clock: ManualClock
) -> None:
    from app.integrations import github

    await _destination(services, world, "github", repo="acme/shop", labels=[])
    session_id = await _ended_session(services, world)
    [row] = await _deliveries(world, session_id=session_id)
    # It made its issue, the answer was lost, and the row ended dead; then someone pressed retry.
    issue = {"number": 9, "body": f"report\n\n{github.marker(row['_id'])}", "html_url": "u"}
    await world.raw["deliveries"].update_one(
        {"_id": row["_id"]},
        {"$set": {"status": "dead", "last_error": "GitHub HTTP 502", "attempts": 12}},
    )
    actor, access = await org_access_for(services, world)
    await manage.retry_delivery(services, actor, access, world.a.project_id, row["_id"])
    made: list[httpx.Request] = []

    def gh(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            made.append(request)
            return httpx.Response(201, json={"number": 10, "html_url": "u2"})
        return httpx.Response(200, json=[issue])

    assert await _worker(services, gh).run_once()
    [row] = await _deliveries(world, session_id=session_id)
    assert row["status"] == "succeeded" and row["external_id"] == "acme/shop#9" and not made


# --- webhooks -------------------------------------------------------------------------------------


def test_signatures_verify_reject_tampering_and_replays_and_carry_both_secrets_after_rotation() -> (
    None
):
    body = webhook.encode("evt_1", "session.completed", "2026-01-01T00:00:00Z", {"a": 1})
    header = webhook.signature_header(["whsec_new", "whsec_old"], 1_000, body)
    assert webhook.verify(header, "whsec_new", body, now=1_010)
    assert webhook.verify(header, "whsec_old", body, now=1_010)
    assert not webhook.verify(header, "whsec_other", body, now=1_010)
    assert not webhook.verify(header, "whsec_new", body + b" ", now=1_010)
    assert not webhook.verify(header, "whsec_new", body, now=1_000 + 301)
    assert json.loads(body) == {
        "id": "evt_1",
        "type": "session.completed",
        "created_at": "2026-01-01T00:00:00Z",
        "data": {"a": 1},
    }


async def test_a_delivered_webhook_is_signed_with_a_stable_event_id(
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
    old = made["secret"]
    rotated = await manage.rotate_secret(
        services, actor, access, world.a.project_id, made["destination"]["id"]
    )
    session_id = await _ended_session(services, world)
    seen: list[httpx.Request] = []
    answers = [httpx.Response(500), httpx.Response(200)]

    def receiver(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answers.pop(0)

    worker = _worker(services, receiver)
    assert await worker.run_once()
    clock.advance(hours=7)
    assert await worker.run_once()
    first, second = seen
    assert first.headers["Showbug-Event-Id"] == second.headers["Showbug-Event-Id"]
    assert json.loads(second.content)["id"] == second.headers["Showbug-Event-Id"]
    assert second.headers["Host"] == "hooks.example"
    for secret in (rotated["secret"], old):  # the old one is still honoured for 24 hours
        assert webhook.verify(second.headers["Showbug-Signature"], secret, second.content)
    assert json.loads(second.content)["data"]["session_id"] == session_id


# --- SSRF -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "192.168.0.10",
        "172.16.0.1",
        "169.254.169.254",
        "::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "0.0.0.0",
        # IPv6 forms that carry an IPv4 address: NAT64 (RFC 6052), IPv4-compatible, IPv4-translated
        "64:ff9b::a9fe:a9fe",
        "64:ff9b::a00:5",
        "::169.254.169.254",
        "::ffff:0:a9fe:a9fe",
    ],
)
async def test_private_loopback_and_link_local_addresses_are_refused(address: str) -> None:
    async def resolve(_h: str, _p: int) -> list[str]:
        return ["93.184.216.34", address]  # one bad answer is enough to refuse

    with pytest.raises(UnsafeUrl) as refused:
        await vetted_address("hooks.example", 443, allow_private=False, resolve=resolve)
    assert refused.value.reason == "private_address"


async def test_nat64_to_a_public_address_is_allowed() -> None:
    async def resolve(_h: str, _p: int) -> list[str]:
        return ["64:ff9b::5db8:d822"]  # 93.184.216.34 through DNS64, on an IPv6-only host

    address = await vetted_address("hooks.example", 443, allow_private=False, resolve=resolve)
    assert str(address) == "64:ff9b::5db8:d822"


async def test_production_needs_https_and_never_follows_a_redirect() -> None:
    with pytest.raises(UnsafeUrl):
        check_url("http://hooks.example/in", production=True)
    with pytest.raises(UnsafeUrl):
        check_url("https://user:pw@hooks.example/in", production=True)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(302, headers={"Location": "http://169.254.169.254/"})
        )
    )
    with pytest.raises(Exception) as refused:
        await webhook.send(
            client,
            "https://hooks.example/in",
            event_id="evt_1",
            body=b"{}",
            secrets_=["s"],
            production=True,
            resolve=public,
        )
    assert "redirect" in str(refused.value)


# --- secrets at rest ------------------------------------------------------------------------------


async def test_tokens_are_sealed_at_rest_and_never_returned(
    services: Services, world: World
) -> None:
    def linear(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "lin_api_supersecret"
        return httpx.Response(
            200,
            json={
                "data": {"organization": {"id": "o1", "name": "Acme"}, "viewer": {"name": "Ann"}}
            },
        )

    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    access = await org_access(services, actor, world.a.org_id, "admin")
    client = httpx.AsyncClient(transport=httpx.MockTransport(linear))
    shown = await connections.connect_linear_key(
        services, actor, access, {"apiKey": "lin_api_supersecret"}, client
    )
    assert shown["account"]["name"] == "Acme" and "supersecret" not in json.dumps(
        shown, default=str
    )
    raw = await world.raw["connections"].find_one({"_id": shown["id"]})
    assert raw["secret_enc"].startswith("v") and "supersecret" not in json.dumps(raw, default=str)
    listed = await connections.overview(services, access)
    assert "secret_enc" not in json.dumps(listed, default=str)
    assert await world.raw["audit_events"].find_one({"action": "connection.created"}) is not None


# --- the dashboard routes, OAuth state and GitHub App events --------------------------------------


async def test_only_admins_manage_integrations_and_viewers_see_them(
    services: Services, world: World
) -> None:
    from app_kit import api_client, assert_error, bearer, make_app
    from tenancy_kit import add_member

    from app.routes import integrations

    app = make_app(services, integrations.router, integrations.public)
    app.state.ticket_http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(500))
    )
    base = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/integrations"
    viewer = await add_member(world.raw, world.a, "viewer")
    async with api_client(app) as client:
        made = await client.post(
            f"{base}/webhook", json={"url": "https://127.0.0.1:9/in"}, headers=bearer(world.a.token)
        )
        assert made.status_code == 201, made.text
        assert made.json()["secret"].startswith("whsec_")
        seen = await client.get(base, headers=bearer(viewer.token))
        assert [d["kind"] for d in seen.json()["destinations"]] == ["webhook"]
        assert "whsec_" not in seen.text
        assert_error(
            await client.post(
                f"{base}/webhook", json={"url": "https://x.example"}, headers=bearer(viewer.token)
            ),
            403,
            "forbidden",
        )
        other = f"/api/v1/orgs/{world.b.org_id}/projects/{world.b.project_id}/integrations"
        assert_error(await client.get(other, headers=bearer(world.a.token)), 404, "not_found")
        hook = "/api/v1/integrations/github/webhook"
        assert_error(
            await client.post(hook, content=b"{}", headers={"X-Hub-Signature-256": "sha256=00"}),
            401,
            "unauthenticated",
        )


async def test_an_oauth_state_is_single_use_and_bound_to_the_user_who_started_it(
    services: Services, world: World
) -> None:
    from dataclasses import replace
    from urllib.parse import parse_qs, urlsplit

    from tenancy_kit import add_member

    from app.tenancy.errors import Invalid

    services = replace(
        services,
        settings=replace(services.settings, linear_client_id="cid", linear_client_secret="csecret"),
    )
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    access = await org_access(services, actor, world.a.org_id, "admin")
    started = await connections.start_oauth(services, actor, access, "linear", world.a.project_id)
    query = parse_qs(urlsplit(started["url"]).query)
    assert query["code_challenge_method"] == ["S256"] and query["actor"] == ["app"]
    state = query["state"][0]

    def linear(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            form = parse_qs(request.content.decode())
            assert form["code_verifier"][0] and form["code"] == ["the-code"]
            return httpx.Response(
                200,
                json={"access_token": "lin_oauth_tok", "refresh_token": "r", "expires_in": 3600},
            )
        return httpx.Response(
            200, json={"data": {"organization": {"id": "o", "name": "Acme"}, "viewer": {}}}
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(linear))
    stranger = await add_member(world.raw, world.a, "admin", "other")
    other = Actor(stranger.user_id, "", None, None, "")
    body = {"provider": "linear", "state": state, "code": "the-code"}
    with pytest.raises(Invalid):
        await connections.complete_oauth(services, other, body, http)  # and that burned the state
    with pytest.raises(Invalid):
        await connections.complete_oauth(services, actor, body, http)

    fresh = await connections.start_oauth(services, actor, access, "linear", world.a.project_id)
    state = parse_qs(urlsplit(fresh["url"]).query)["state"][0]
    done = await connections.complete_oauth(services, actor, {**body, "state": state}, http)
    assert done["projectId"] == world.a.project_id  # the page it started from
    row = await world.raw["connections"].find_one({"_id": done["connectionId"]})
    assert row["auth"] == "oauth" and row["status"] == "active" and row["refresh_enc"]
    assert "lin_oauth_tok" not in json.dumps(row, default=str)
    with pytest.raises(Invalid):
        await connections.complete_oauth(services, actor, {**body, "state": state}, http)


async def test_an_uninstalled_github_app_takes_its_connection_and_destinations_offline(
    services: Services, world: World
) -> None:
    conn = await _connection(
        services, world, "github", auth="app", config={"installation_id": "42"}
    )
    dest = await _destination(services, world, "github", conn, repo="acme/shop")
    body = json.dumps({"action": "deleted", "installation": {"id": 42}}).encode()
    assert connections.github_signature_ok(
        "s3cret", body, "sha256=" + __import__("hmac").new(b"s3cret", body, "sha256").hexdigest()
    )
    assert not connections.github_signature_ok("s3cret", body, "sha256=00")
    await connections.github_event(services, "installation", body)
    row = await world.raw["connections"].find_one({"_id": conn["_id"]})
    assert row["status"] == "error" and "uninstalled" in row["health"]["last_error"]
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    access = await org_access(services, actor, world.a.org_id, "admin")
    shown = (await manage.overview(services, access, world.a.project_id))["destinations"]
    assert [(d["id"], d["status"]) for d in shown] == [(dest["_id"], "error")]

    again = json.dumps({"action": "unsuspend", "installation": {"id": 42}}).encode()
    await connections.github_event(services, "installation", again)
    assert (await world.raw["connections"].find_one({"_id": conn["_id"]}))["status"] == "active"


async def test_repeated_endpoint_failures_open_the_circuit_and_defer_the_queue(
    services: Services, world: World, clock: ManualClock
) -> None:
    dest = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    for _ in range(6):
        await _ended_session(services, world)
    worker = _worker(services, lambda _r: httpx.Response(503))
    for _ in range(5):
        assert await worker.run_once()
    row = await world.raw["destinations"].find_one({"_id": dest["_id"]})
    assert row["health"]["failures"] == 5 and row["health"]["open_until"] > clock.now()
    assert not await worker.run_once()  # everything for that destination now waits for the circuit


async def test_the_github_webhook_reads_a_capped_body_before_it_checks_the_signature(
    services: Services,
) -> None:
    from app_kit import api_client, assert_error, make_app

    from app.routes import integrations

    app = make_app(services, integrations.public)
    hook, cap = "/api/v1/integrations/github/webhook", integrations.MAX_WEBHOOK_BYTES
    big = b"x" * (cap + 1)

    async def chunked():  # no Content-Length: the size is only known by counting
        for start in range(0, len(big), 65_536):
            yield big[start : start + 65_536]

    async with api_client(app) as client:
        assert_error(await client.post(hook, content=big), 413, "too_large")
        assert_error(await client.post(hook, content=chunked()), 413, "too_large")
        # At the cap the body is read and judged by its signature, as before.
        assert_error(await client.post(hook, content=b"x" * cap), 401, "unauthenticated")


# --- the summary model is down ---------------------------------------------------------------------


async def test_a_model_outage_is_retried_with_the_delivery_and_the_last_try_sends_the_fallback(
    services: Services, world: World
) -> None:
    from dataclasses import replace

    services = replace(services, settings=replace(services.settings, openai_api_key="sk-x"))
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    session_id = await _ended_session(services, world)
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(503)
        sent.append(json.loads(request.content))
        return httpx.Response(200)

    worker = _worker(services, handler)
    assert await worker.run_once()
    [row] = await _deliveries(world)
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["status"] == "pending" and "HTTP 503" in row["last_error"] and not sent
    assert session.get("ticket_draft") is None  # nothing stored for good
    dest = await world.raw["destinations"].find_one({"_id": hook["_id"]})
    assert dest["health"]["failures"] == 0 and not dest["health"].get("last_error")

    # The last try sends the deterministic report rather than nothing.
    await world.raw["deliveries"].update_one(
        {"_id": row["_id"]},
        {"$set": {"attempts": row["max_attempts"] - 1, "next_attempt_at": services.clock.now()}},
    )
    assert await worker.run_once()
    [row] = await _deliveries(world)
    session = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["status"] == "succeeded" and len(sent) == 1
    assert session["ticket_draft"]["title"]
