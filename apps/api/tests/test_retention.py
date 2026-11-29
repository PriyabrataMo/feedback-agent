"""
Retention: what the database deletes on its own, and that every row it is meant to delete can be deleted.

MongoDB's TTL monitor removes a document only when the indexed field holds a date. A row in a status the index
covers (its partial filter) whose `done_at` is null, missing or a string is never removed, and nothing else
removes it: a sent invitation keeps its address, a delivery its payload. The validators allow a null `done_at`
(a live row has none), so only the code that settles a row stands between it and that.

These tests pin the TTL indexes the migrations make, settle email jobs and deliveries every way the code does,
and check each row against the index the database actually holds: its own partial filter, so a status added on
one side and not the other shows up here.
"""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest_asyncio
from app_kit import RecordingEmail, api_client, bearer, make_app
from tenancy_kit import ManualClock, World

from app.integrations import connections, manage
from app.integrations.destinations import seal, storable
from app.integrations.worker import DeliveryWorker
from app.mail.sender import EmailError
from app.routes import dashboard
from app.state import Services
from app.tenancy.dashboard_auth import Actor, OrgAccess, org_access
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import OrgScope, ProjectScope

THIRTY_DAYS = 30 * 24 * 3600

# Every TTL index, as "collection.index": (the date field it reads, seconds kept after it, its partial filter).
TTL: dict[str, tuple[str, int, dict[str, Any] | None]] = {
    "auth_tokens.expires_ttl": ("expires_at", 0, None),
    "deliveries.done_ttl": (
        "done_at",
        THIRTY_DAYS,
        {"status": {"$in": ["succeeded", "cancelled"]}},
    ),
    "device_codes.expires_ttl": ("expires_at", 3600, None),
    "email_jobs.done_ttl": (
        "done_at",
        THIRTY_DAYS,
        {"status": {"$in": ["succeeded", "dead", "cancelled"]}},
    ),
    "idempotency_keys.expires_ttl": ("expires_at", 0, None),
    # Background jobs (migration 0012): a finished job is kept 30 days, like an email job.
    "jobs.done_ttl": (
        "done_at",
        THIRTY_DAYS,
        {"status": {"$in": ["succeeded", "dead", "cancelled"]}},
    ),
    "oauth_states.expires_ttl": ("expires_at", 0, None),
    "usage_counters.expires_ttl": ("expires_at", 0, None),
}


async def _ttl_indexes(raw: Any) -> dict[str, tuple[str, int, dict[str, Any] | None]]:
    found: dict[str, tuple[str, int, dict[str, Any] | None]] = {}
    for name in await raw.list_collection_names():
        for index, info in (await raw[name].index_information()).items():
            if "expireAfterSeconds" in info:
                [(field, _direction)] = info["key"]
                partial = info.get("partialFilterExpression")
                found[f"{name}.{index}"] = (
                    field,
                    int(info["expireAfterSeconds"]),
                    dict(partial) if partial is not None else None,
                )
    return found


async def _kept_for_ever(raw: Any) -> list[str]:
    """Each row a TTL index covers but can never expire, because the field it reads holds no date."""
    found: list[str] = []
    for key, (field, _seconds, partial) in (await _ttl_indexes(raw)).items():
        undated: dict[str, Any] = {field: {"$not": {"$type": "date"}}}
        query = {"$and": [partial, undated]} if partial else undated
        async for row in raw[key.split(".")[0]].find(query, {"status": 1, field: 1}):
            found.append(f"{key}: {row['_id']} {row.get('status')!r} {field}={row.get(field)!r}")
    return found


async def _covered(raw: Any, key: str) -> set[str]:
    """The ids of the rows the TTL index `key` covers, by its partial filter as the database holds it."""
    _field, _seconds, partial = (await _ttl_indexes(raw))[key]
    return set(await raw[key.split(".")[0]].distinct("_id", partial or {}))


async def test_the_database_expires_what_retention_promises(world: World) -> None:
    """A TTL index dropped, shortened or narrowed by a migration changes what is kept, so each one is pinned."""
    assert await _ttl_indexes(world.raw) == TTL


# --- email jobs: they hold the address an invitation went to ----------------------------------------


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_app(services, dashboard.router)) as http:
        yield http


def _mail_worker(services: Services) -> DeliveryWorker:
    transport = httpx.MockTransport(lambda _request: httpx.Response(500))
    return DeliveryWorker(services, client=httpx.AsyncClient(transport=transport), owner="w1")


async def _invite(client: httpx.AsyncClient, world: World, address: str) -> str:
    response = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/invites",
        json={"email": address, "role": "member"},
        headers=bearer(world.a.token),
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def test_every_way_an_email_job_ends_leaves_a_row_the_database_will_expire(
    client: httpx.AsyncClient,
    world: World,
    services: Services,
    clock: ManualClock,
    email: RecordingEmail,
) -> None:
    worker = _mail_worker(services)
    sent = await _invite(client, world, "sent@example.com")
    assert await worker.run_once()
    email.fail_next(EmailError("SES MessageRejected", retryable=False))
    refused = await _invite(client, world, "refused@example.com")
    assert await worker.run_once()
    revoked = await _invite(client, world, "revoked@example.com")
    gone = await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/invites/{revoked}", headers=bearer(world.a.token)
    )
    assert gone.status_code == 204, gone.text
    assert await worker.run_once()
    waiting = await _invite(client, world, "waiting@example.com")  # not sent yet

    jobs = {
        job["invite_id"]: job
        for job in await world.raw["email_jobs"].find({"org_id": world.a.org_id}).to_list(None)
    }
    status = {invite: job["status"] for invite, job in jobs.items()}
    assert status == {
        sent: "succeeded",
        refused: "dead",
        revoked: "cancelled",
        waiting: "pending",
    }
    assert await _kept_for_ever(world.raw) == []
    settled = {jobs[invite]["_id"] for invite in (sent, refused, revoked)}
    assert await _covered(world.raw, "email_jobs.done_ttl") == settled
    assert all(jobs[invite]["done_at"] == clock.now() for invite in (sent, refused, revoked))
    assert jobs[waiting].get("done_at") is None  # a job still to send is never expired


# --- deliveries ------------------------------------------------------------------------------------


async def _public(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def _http(status: int, seen: list[httpx.Request] | None = None) -> httpx.AsyncClient:
    def answer(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status)

    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


def _worker(services: Services, status: int) -> DeliveryWorker:
    return DeliveryWorker(services, client=_http(status), owner="w1", resolve=_public)


async def _connection(services: Services, world: World) -> dict[str, Any]:
    now = services.clock.now()
    row: dict[str, Any] = {
        "_id": new_id("con"),
        "org_id": world.a.org_id,
        "kind": "linear",
        "auth": "api_key",
        "status": "active",
        "account": {"id": "acct-1", "name": "test"},
        "config": {},
        "health": {},
        "created_at": now,
        "updated_at": now,
    }
    row["secret_enc"] = seal(services.secrets, row, "token", "linear-secret-value")
    stored = {k: v for k, v in row.items() if k != "org_id"}
    await services.mongo.org(OrgScope(world.a.org_id)).coll("connections").insert_one(stored)
    return row


async def _destination(
    services: Services, world: World, kind: str, connection: dict[str, Any] | None = None
) -> str:
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    now = services.clock.now()
    row: dict[str, Any] = {
        "_id": new_id("dst"),
        "org_id": scope.org_id,
        "project_id": scope.project_id,
        "kind": kind,
        "status": "active",
        "auth": "secret",
        "account": {"name": "test"},
        "config": {"url": "https://hooks.example/in", "events": ["session.completed"]},
        "health": {"failures": 0},
        "created_at": now,
        "updated_at": now,
    }
    if kind == "webhook":
        row["secret_enc"] = seal(services.secrets, row, "webhook", "webhook-secret-value")
    else:
        assert connection is not None
        row |= {"connection_id": connection["_id"], "auth": connection["auth"], "config": {}}
    await services.mongo.project(scope).coll("destinations").insert_one(storable(row))
    return str(row["_id"])


async def _ended_session(services: Services, world: World) -> str:
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    store = MongoSessions(services.mongo, scope, services.clock.now(), 600)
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


async def _admin(services: Services, world: World) -> tuple[Actor, OrgAccess]:
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    return actor, await org_access(services, actor, world.a.org_id, "admin")


async def _set_status(world: World, destination_id: str, status: str) -> None:
    await world.raw["destinations"].update_one(
        {"_id": destination_id}, {"$set": {"status": status}}
    )


async def test_every_way_a_delivery_ends_leaves_a_row_the_database_will_expire(
    services: Services, world: World, clock: ManualClock
) -> None:
    actor, access = await _admin(services, world)
    project = world.a.project_id

    # Sent.
    first = await _destination(services, world, "webhook")
    sent = await _ended_session(services, world)
    assert await _worker(services, 200).run_once()
    # Its destination went while it waited: the worker cancels it.
    orphaned = await _ended_session(services, world)
    await world.raw["destinations"].delete_one({"_id": first})
    assert await _worker(services, 200).run_once()

    # A destination removed with one dead and one waiting: both cancelled.
    second = await _destination(services, world, "webhook")
    one, two = await _ended_session(services, world), await _ended_session(services, world)
    await _set_status(world, second, "error")
    assert await _worker(services, 200).run_once()  # nowhere to send it: dead
    await manage.remove(services, actor, access, project, second)

    # A connection removed with its destination's delivery still waiting: cancelled.
    linear = await _connection(services, world)
    await _destination(services, world, "linear", linear)
    tracked = await _ended_session(services, world)
    told: list[httpx.Request] = []
    await connections.disconnect(services, actor, access, linear["_id"], _http(500, told))
    assert told == []  # an API key is only forgotten

    # Dead, retried by an admin, then sent: kept for 30 days from when it was sent.
    third = await _destination(services, world, "webhook")
    retried = await _ended_session(services, world)
    await _set_status(world, third, "error")
    assert await _worker(services, 200).run_once()
    [dead] = await world.raw["deliveries"].find({"session_id": retried}).to_list(None)
    assert (dead["status"], dead["done_at"]) == ("dead", clock.now())
    await _set_status(world, third, "active")
    clock.advance(minutes=5)
    await manage.retry_delivery(services, actor, access, project, dead["_id"])
    again = await world.raw["deliveries"].find_one({"_id": dead["_id"]})
    assert (again["status"], again["done_at"]) == ("pending", None)  # live again: never expired
    clock.advance(minutes=1)
    assert await _worker(services, 200).run_once()

    # "Send test event", which succeeded.
    tested = await manage.test(services, actor, access, project, third, _http(200), _public)
    assert tested["ok"]

    rows = await world.raw["deliveries"].find({}).to_list(None)
    status = {row["session_id"]: row["status"] for row in rows}
    assert status == {
        sent: "succeeded",
        orphaned: "cancelled",
        one: "cancelled",
        two: "cancelled",
        tracked: "cancelled",
        retried: "succeeded",
        "test": "succeeded",
    }
    assert await _kept_for_ever(world.raw) == []
    assert await _covered(world.raw, "deliveries.done_ttl") == {row["_id"] for row in rows}
    [done] = [row for row in rows if row["session_id"] == retried]
    assert done["done_at"] == clock.now()  # from its success, not from when it died


async def test_failed_test_events_do_not_pile_up_for_ever(
    services: Services, world: World, clock: ManualClock
) -> None:
    """
    "Send test event" logs each try as a delivery marked `test`. A failed one is `dead`, which the TTL never
    expires (a dead row waits for a retry), and a test row is never retried: so every failed test stayed for as
    long as its destination did, however often an admin, a token or an agent pressed the button. A destination
    keeps its newest ten tests; its real deliveries and other destinations' tests are left alone.
    """
    actor, access = await _admin(services, world)
    project = world.a.project_id
    hook = await _destination(services, world, "webhook")
    real = await _ended_session(services, world)
    await _set_status(world, hook, "error")
    assert await _worker(services, 200).run_once()  # a real delivery, dead: it waits for a retry
    await _set_status(world, hook, "active")
    other = await _destination(services, world, "webhook")
    for _ in range(3):
        assert (await manage.test(services, actor, access, project, other, _http(200), _public))[
            "ok"
        ]

    for _ in range(25):
        clock.advance(seconds=1)
        tested = await manage.test(services, actor, access, project, hook, _http(500), _public)
        assert not tested["ok"]

    tests = await world.raw["deliveries"].find({"destination_id": hook, "test": True}).to_list(None)
    assert len(tests) == 10
    assert sorted(row["created_at"] for row in tests) == [
        clock.now() - timedelta(seconds=n) for n in range(9, -1, -1)
    ]  # the newest ten
    [dead] = await world.raw["deliveries"].find({"session_id": real}).to_list(None)
    assert dead["status"] == "dead"
    assert await world.raw["deliveries"].count_documents({"destination_id": other}) == 3
