"""
What happens to a tenant's data over time (app/tenancy/lifecycle.py, app/tenancy/jobs.py): the job queue's
outcomes, retention and the job that expires old sessions, abandoned sessions, deleting an organisation with a
grace period, and the scheduler that asks for all of it. The database is real and so is the worker.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import MemoryStorage, api_client, assert_error, bearer, make_platform_app
from tenancy_kit import NOW, ManualClock, World, add_member

from app import cli, config
from app.config import Settings
from app.integrations.queue import LEASE, Queue, new_delivery
from app.integrations.worker import DeliveryWorker
from app.routes import sdk
from app.state import Services
from app.tenancy import lifecycle
from app.tenancy.errors import Invalid
from app.tenancy.jobs import MAX_ATTEMPTS, JobError, expire_job, finalize_job, process
from app.tenancy.scope import ProjectScope

DAY = timedelta(days=1)


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def worker_for(services: Services, owner: str = "w1") -> DeliveryWorker:
    transport = httpx.MockTransport(lambda _request: httpx.Response(500))
    return DeliveryWorker(services, client=httpx.AsyncClient(transport=transport), owner=owner)


async def put_job(world: World, job: dict[str, Any], org_id: str | None = None) -> dict[str, Any]:
    """The row as the scheduler writes it, through the raw driver (it adds the org's id itself)."""
    row = {**job, "org_id": org_id or world.a.org_id}
    await world.raw["jobs"].insert_one(row)
    return row


def jobs_queue(services: Services) -> Queue:
    return Queue(services.mongo, "job_queue", "jobs", max_attempts=MAX_ATTEMPTS)


# --- the queue's outcomes --------------------------------------------------------------------------------


class Handlers:
    """A handler that does what the test says, and the settings it was called with."""

    def __init__(self, outcome: bool | BaseException = True) -> None:
        self.outcome, self.calls = outcome, 0

    async def __call__(self, services: Services, doc: Mapping[str, Any]) -> bool:
        self.calls += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


async def run(services: Services, world: World, handler: Handlers, owner: str = "w1") -> dict:
    """Queue an expire job, claim it as `owner`, run `handler` as its handler, return the row after."""
    row = await put_job(world, expire_job(world.a.org_id, services.clock.now()))
    doc = await jobs_queue(services).claim(owner, services.clock.now())
    assert doc is not None and doc["_id"] == row["_id"]
    await process(services, doc, owner, {"expire": handler})
    return await world.raw["jobs"].find_one({"_id": row["_id"]})


async def test_a_job_is_claimed_by_one_worker_and_by_another_only_when_the_lease_runs_out(
    services: Services, world: World, clock: ManualClock
) -> None:
    await put_job(world, expire_job(world.a.org_id, NOW))
    queue = jobs_queue(services)
    first = await queue.claim("w1", clock.now())
    assert first is not None and first["status"] == "running" and first["attempts"] == 1
    assert await queue.claim("w2", clock.now()) is None  # held
    clock.advance(seconds=LEASE.total_seconds() + 1)
    again = await queue.claim("w2", clock.now())  # w1 died: its lease ran out
    assert again is not None and again["lease_owner"] == "w2" and again["attempts"] == 2


async def test_a_job_whose_last_attempt_never_settles_is_dead_not_reclaimed_for_ever(
    services: Services, world: World, clock: ManualClock
) -> None:
    """A job that kills its worker (or times out) every time ends after its kind's attempts, like a delivery."""
    row = await put_job(world, expire_job(world.a.org_id, NOW))
    queue = jobs_queue(services)
    for attempt in range(1, MAX_ATTEMPTS["expire"] + 1):
        taken = await queue.claim("stuck", clock.now())
        assert taken is not None and taken["attempts"] == attempt
        clock.advance(seconds=LEASE.total_seconds() + 1)  # it never settles
    assert await queue.claim("stuck", clock.now()) is None  # the last attempt was the last

    assert not await worker_for(services).run_once()  # the worker sweeps it to dead
    after = await world.raw["jobs"].find_one({"_id": row["_id"]})
    assert after["status"] == "dead" and after["lease_owner"] is None and after["done_at"]
    assert "never finished" in after["last_error"]


async def test_a_job_that_finishes_is_succeeded_and_lets_go_of_its_lease(
    services: Services, world: World
) -> None:
    row = await run(services, world, Handlers(True))
    assert row["status"] == "succeeded" and row["done_at"] == NOW
    assert (row["lease_owner"], row["lease_until"], row["last_error"]) == (None, None, None)


async def test_a_job_with_more_to_do_goes_back_at_once_without_spending_an_attempt(
    services: Services, world: World
) -> None:
    row = await run(services, world, Handlers(False))
    assert row["status"] == "pending" and row["next_attempt_at"] == NOW
    assert row["attempts"] == 0  # the claim counted one, and it is given back
    assert (row["lease_owner"], row["lease_until"]) == (None, None)


async def test_a_failure_is_tried_again_later_and_then_given_up_on(
    services: Services, world: World, clock: ManualClock
) -> None:
    row = await run(services, world, Handlers(JobError("storage is unavailable")))
    assert row["status"] == "pending" and row["next_attempt_at"] > NOW
    assert row["last_error"] == "storage is unavailable" and row["attempts"] == 1
    # the last attempt that is allowed ends it
    await world_set(world, row["_id"], attempts=row["max_attempts"] - 1)
    clock.set(row["next_attempt_at"])
    doc = await jobs_queue(services).claim("w1", clock.now())
    assert doc is not None and doc["attempts"] == doc["max_attempts"]
    await process(services, doc, "w1", {"expire": Handlers(JobError("storage is unavailable"))})
    final = await world.raw["jobs"].find_one({"_id": row["_id"]})
    assert final["status"] == "dead" and final["done_at"] == clock.now()


async def world_set(world: World, job_id: str, **fields: Any) -> None:
    await world.raw["jobs"].update_one({"_id": job_id}, {"$set": fields})


async def test_a_failure_that_cannot_succeed_is_dead_at_once(
    services: Services, world: World
) -> None:
    row = await run(services, world, Handlers(JobError("not possible", retryable=False)))
    assert row["status"] == "dead" and row["last_error"] == "not possible"


async def test_a_bug_in_a_handler_is_an_attempt_and_its_message_is_not_kept(
    services: Services, world: World, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "sk-proj-abcdefghijklmnop leaked in an exception"
    with caplog.at_level(logging.ERROR, logger="showbug.jobs"):
        row = await run(services, world, Handlers(RuntimeError(secret)))
    assert row["status"] == "pending" and row["last_error"] == "internal error: RuntimeError"
    assert secret not in str(row)


async def test_a_worker_that_lost_its_lease_changes_nothing(
    services: Services, world: World
) -> None:
    class Slow(Handlers):
        async def __call__(self, services: Services, doc: Mapping[str, Any]) -> bool:
            # while it works, another worker takes the job over
            await world.raw["jobs"].update_one({"_id": doc["_id"]}, {"$set": {"lease_owner": "w2"}})
            return True

    row = await run(services, world, Slow())
    assert row["status"] == "running" and row["lease_owner"] == "w2"  # the new holder decides


async def test_the_same_work_is_queued_once_whoever_asks(services: Services, world: World) -> None:
    job = expire_job(world.a.org_id, NOW)
    row = {"org_id": world.a.org_id}
    assert await lifecycle._queue(services, "purge_discovery", row, job) == 1
    again = expire_job(world.a.org_id, NOW)  # another worker's attempt: a new row, the same key
    assert await lifecycle._queue(services, "purge_discovery", row, again) == 0
    assert await world.raw["jobs"].count_documents({}) == 1
    tomorrow = expire_job(world.a.org_id, NOW + DAY)
    assert await lifecycle._queue(services, "purge_discovery", row, tomorrow) == 1


async def test_the_queue_reports_its_depth(
    services: Services, world: World, clock: ManualClock
) -> None:
    await put_job(world, expire_job(world.a.org_id, NOW))
    await put_job(world, finalize_job("ses_x", NOW, delay=timedelta(hours=1)))  # not due
    clock.advance(minutes=3)
    stats = await jobs_queue(services).stats(clock.now())
    assert stats == {"due": 1, "oldestDueSeconds": 180.0, "dead": 0}


# --- retention -------------------------------------------------------------------------------------------


def org_url(world: World, tail: str = "") -> str:
    return f"/api/v1/orgs/{world.a.org_id}{tail}"


CHOICES = [10, 15, 30, 45, 60, 90]


def view(days: int, *, custom: bool = False) -> dict[str, Any]:
    return {
        "retentionDays": days,
        "choices": CHOICES,
        "custom": custom,
        "default": 90,
        "deletionGraceDays": 7,
    }


async def retention_events(world: World) -> list[dict[str, Any]]:
    return (
        await world.raw["audit_events"]
        .find({"action": "org.retention_changed"})
        .sort("at", 1)
        .to_list()
    )


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (None, 90),
        (30, 30),
        (90, 90),
        (200, 200),
        (365, 365),
        (7, 10),
        (9999, 365),
        (True, 90),
        ("30", 90),
    ],
)
def test_an_org_keeps_its_sessions_90_days_until_its_own_retention_says_otherwise(
    stored: Any, expected: int
) -> None:
    org = {} if stored is None else {"retention_days": stored}
    assert lifecycle.retention_days(org) == expected


async def test_a_new_org_and_an_existing_org_without_a_setting_both_get_90_days(
    client: httpx.AsyncClient, world: World
) -> None:
    assert "retention_days" not in await world.raw["orgs"].find_one({"_id": world.a.org_id})
    got = await client.get(org_url(world, "/retention"), headers=bearer(world.a.token))
    assert got.status_code == 200 and got.json() == view(90)


@pytest.mark.parametrize("days", CHOICES)
async def test_the_owner_may_pick_each_of_the_six_and_every_change_is_audited(
    client: httpx.AsyncClient, world: World, days: int
) -> None:
    auth = bearer(world.a.token)
    put = await client.put(org_url(world, "/retention"), json={"days": days}, headers=auth)
    assert put.status_code == 200 and put.json() == view(days)
    assert (await client.get(org_url(world, "/retention"), headers=auth)).json() == view(days)
    assert (await world.raw["orgs"].find_one({"_id": world.a.org_id}))["retention_days"] == days
    [event] = await retention_events(world)
    assert event["actor"] == {"type": "user", "id": world.a.user_id}
    assert event["meta"] == {"days": days, "previous": 90}
    assert "via" not in event


async def test_each_change_is_its_own_audit_event_with_what_it_was_before(
    client: httpx.AsyncClient, world: World
) -> None:
    auth = bearer(world.a.token)
    for days in (30, 10, 90):
        assert (
            await client.put(org_url(world, "/retention"), json={"days": days}, headers=auth)
        ).status_code == 200
    metas = [e["meta"] for e in await retention_events(world)]
    assert metas == [
        {"days": 30, "previous": 90},
        {"days": 10, "previous": 30},
        {"days": 90, "previous": 10},
    ]


@pytest.mark.parametrize(
    "days", [None, 0, 7, 14, 20, 31, 91, 120, 365, 366, -5, "30", True, 30.0, 1.5, [], {}]
)
async def test_anything_but_the_six_is_refused_with_422_and_nothing_changes(
    client: httpx.AsyncClient, world: World, days: Any
) -> None:
    put = await client.put(
        org_url(world, "/retention"), json={"days": days}, headers=bearer(world.a.token)
    )
    assert_error(put, 422, "invalid_retention")
    assert "retention_days" not in await world.raw["orgs"].find_one({"_id": world.a.org_id})
    assert await retention_events(world) == []


async def test_a_body_without_days_is_refused(client: httpx.AsyncClient, world: World) -> None:
    put = await client.put(org_url(world, "/retention"), json={}, headers=bearer(world.a.token))
    assert_error(put, 422, "invalid_retention")


async def test_only_a_signed_in_owner_may_change_the_retention_and_an_admin_may_read_it(
    client: httpx.AsyncClient, world: World
) -> None:
    admin = await add_member(world.raw, world.a, "admin")
    member = await add_member(world.raw, world.a, "member")
    url = org_url(world, "/retention")
    assert (await client.get(url, headers=bearer(admin.token))).json() == view(90)
    assert_error(
        await client.put(url, json={"days": 15}, headers=bearer(admin.token)), 403, "forbidden"
    )
    assert_error(
        await client.put(url, json={"days": 15}, headers=bearer(member.token)), 403, "forbidden"
    )
    assert_error(await client.get(url, headers=bearer(member.token)), 403, "forbidden")
    assert_error(await client.put(url, json={"days": 15}), 401, "unauthenticated")
    other = await client.put(url, json={"days": 15}, headers=bearer(world.b.token))
    assert_error(other, 404, "not_found")  # another org's owner
    made = await client.post(
        org_url(world, "/tokens"),
        json={"name": "ci", "scopes": ["org:write"]},
        headers=bearer(world.a.token),
    )
    token = made.json()["token"]
    # an API token may hold org:write, but this is the dashboard's own setting
    assert_error(
        await client.put(url, json={"days": 15}, headers=bearer(token)), 403, "session_required"
    )
    assert "retention_days" not in await world.raw["orgs"].find_one({"_id": world.a.org_id})


@pytest.mark.parametrize("days", [91, 120, 180, 365])
async def test_an_operator_sets_a_longer_retention_that_the_page_shows_as_custom(
    client: httpx.AsyncClient, services: Services, world: World, days: int
) -> None:
    got = await lifecycle.operator_set_retention(services, world.a.org_id, days)
    assert got == view(days, custom=True)
    read = await client.get(org_url(world, "/retention"), headers=bearer(world.a.token))
    assert read.json() == view(days, custom=True)
    [event] = await retention_events(world)
    assert event["actor"] == {"type": "operator", "id": "cli"}
    assert event["via"] == {"type": "operator", "id": "cli"}
    assert event["meta"] == {"days": days, "previous": 90}


async def test_after_an_override_the_owner_can_only_go_back_to_one_of_the_six(
    client: httpx.AsyncClient, services: Services, world: World
) -> None:
    await lifecycle.operator_set_retention(services, world.a.org_id, 180)
    auth = bearer(world.a.token)
    for days in (180, 200, 365):
        assert_error(
            await client.put(org_url(world, "/retention"), json={"days": days}, headers=auth),
            422,
            "invalid_retention",
        )
    assert (await world.raw["orgs"].find_one({"_id": world.a.org_id}))["retention_days"] == 180
    back = await client.put(org_url(world, "/retention"), json={"days": 60}, headers=auth)
    assert back.status_code == 200 and back.json() == view(60)
    meta = (await retention_events(world))[-1]["meta"]
    assert meta == {"days": 60, "previous": 180}


@pytest.mark.parametrize("days", [0, 9, 366, 1000, -1, True, "120", 120.0])
async def test_an_operator_override_is_refused_outside_10_to_365_days(
    services: Services, world: World, days: Any
) -> None:
    with pytest.raises(Invalid):
        await lifecycle.operator_set_retention(services, world.a.org_id, days)
    assert "retention_days" not in await world.raw["orgs"].find_one({"_id": world.a.org_id})


async def test_an_operator_override_of_an_org_that_does_not_exist_changes_nothing(
    services: Services, world: World
) -> None:
    assert await lifecycle.operator_set_retention(services, "org_nope", 120) is None
    assert await world.raw["audit_events"].count_documents({"action": "org.retention_changed"}) == 0


async def test_an_operator_override_touches_only_its_own_org(
    services: Services, world: World
) -> None:
    await lifecycle.operator_set_retention(services, world.a.org_id, 365)
    assert "retention_days" not in await world.raw["orgs"].find_one({"_id": world.b.org_id})


def test_the_cli_sets_the_retention_and_refuses_a_bad_number(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, int]] = []

    class FakeServices:
        pass

    @asynccontextmanager
    async def fake_open(_settings: Any) -> AsyncIterator[Any]:
        yield FakeServices()

    async def fake_set(_services: Any, org_id: str, days: int) -> dict[str, Any] | None:
        calls.append((org_id, days))
        if not 10 <= days <= 365:
            raise Invalid("invalid_retention")
        return None if org_id == "org_nope" else view(days, custom=True)

    monkeypatch.setattr(cli, "open_services", fake_open)
    monkeypatch.setattr(cli.Settings, "from_env", staticmethod(lambda: None))
    monkeypatch.setattr(lifecycle, "operator_set_retention", fake_set)

    asyncio.run(cli.set_retention("org_a", "180"))
    assert "org_a: sessions are kept for 180 days" in capsys.readouterr().out
    for org_id, days in (("org_a", "abc"), ("org_a", "-3"), ("org_a", "400"), ("org_nope", "120")):
        with pytest.raises(SystemExit):
            asyncio.run(cli.set_retention(org_id, days))
    assert calls == [("org_a", 180), ("org_a", 400), ("org_nope", 120)]


# --- the job that expires old sessions ---------------------------------------------------------------------


class Old:
    """Alpha's sessions at different ages, each with objects in storage, and bravo's old one beside them."""

    def __init__(self, world: World, storage: MemoryStorage, services: Services) -> None:
        self.world, self.storage, self.services = world, storage, services
        a, b = world.a, world.b
        self.expired = a.session_ids[1]  # ended 100 days ago
        self.recent = a.session_ids[2]  # ended 12 days ago
        self.live = a.session_ids[
            0
        ]  # active, started 100 days ago: it is abandoned before it is expired
        self.abandoned = a.session2_id  # the other project's, abandoned 91 days ago
        self.foreign = b.session_ids[1]  # another org's, far older than any retention

    def prefix(self, session_id: str) -> str:
        a, b = self.world.a, self.world.b
        if session_id == self.abandoned:
            return f"{a.org_id}/{a.project2_id}/{session_id}"
        return (
            f"{b.org_id}/{b.project_id}/{session_id}"
            if session_id == self.foreign
            else f"{a.org_id}/{a.project_id}/{session_id}"
        )

    async def make(self) -> "Old":
        raw = self.world.raw
        ages = {
            self.expired: 100,
            self.recent: 12,
            self.live: 100,
            self.abandoned: 91,
            self.foreign: 500,
        }
        for session_id, days in ages.items():
            fields: dict[str, Any] = {"started_at": NOW - days * DAY}
            if session_id == self.abandoned:
                fields["status"] = "abandoned"
            await raw["sessions"].update_one({"_id": session_id}, {"$set": fields})
            for part in ("media/000000.webm", "events/000000.ndjson"):
                self.storage.objects[f"{self.prefix(session_id)}/{part}"] = (b"x", "x")
        a = self.world.a
        for session_id in (self.expired, self.recent):
            delivery = new_delivery(
                {"_id": "dst_1", "kind": "webhook"}, session_id, "session.completed", NOW
            )
            await (
                self.services.mongo.project(ProjectScope(a.org_id, a.project_id))
                .coll("deliveries")
                .insert_one(delivery)
            )
        return self

    def objects_of(self, session_id: str) -> list[str]:
        return [k for k in self.storage.objects if k.startswith(self.prefix(session_id) + "/")]

    async def exists(self, session_id: str) -> bool:
        return await self.world.raw["sessions"].count_documents({"_id": session_id}) == 1


@pytest_asyncio.fixture
async def old(services: Services, world: World, storage: MemoryStorage) -> Old:
    return await Old(world, storage, services).make()


def expire_doc(world: World) -> dict[str, Any]:
    return {**expire_job(world.a.org_id, NOW), "org_id": world.a.org_id}


async def test_sessions_older_than_the_retention_are_erased_with_their_objects_and_nothing_else(
    services: Services, world: World, old: Old
) -> None:
    assert await lifecycle.expire(services, expire_doc(world)) is True
    for gone in (old.expired, old.abandoned):
        assert not await old.exists(gone) and old.objects_of(gone) == []
    for kept in (old.recent, old.live, old.foreign):  # young enough, live, and another org's
        assert await old.exists(kept) and len(old.objects_of(kept)) == 2
    deliveries = await world.raw["deliveries"].find({}).to_list(None)
    assert [d["session_id"] for d in deliveries] == [old.recent]
    event = await world.raw["audit_events"].find_one({"action": "sessions.expired"})
    assert event["actor"] == {"type": "system", "id": "retention"}
    assert event["meta"] == {"count": 2, "objects": 4, "retention_days": 90}


async def test_an_expired_sessions_comments_go_with_it(
    services: Services, world: World, old: Old
) -> None:
    a = world.a
    for session_id in (old.expired, old.abandoned, old.recent):
        await world.raw["comments"].insert_one(
            {
                "_id": f"cmt_{session_id}",
                "org_id": a.org_id,
                "project_id": a.project2_id if session_id == old.abandoned else a.project_id,
                "session_id": session_id,
                "author_id": a.user_id,
                "body": "The pay button is under the cookie banner",
                "created_at": NOW,
            }
        )
    assert await lifecycle.expire(services, expire_doc(world)) is True
    left = await world.raw["comments"].find({}).to_list(None)
    assert [c["session_id"] for c in left] == [old.recent]


async def test_an_orgs_own_retention_decides(services: Services, world: World, old: Old) -> None:
    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"retention_days": 10}})
    await lifecycle.expire(services, expire_doc(world))
    assert not await old.exists(old.recent)  # 12 days old now counts as old
    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"retention_days": 365}})
    assert (
        await lifecycle.expire(services, expire_doc(world)) is True
    )  # nothing is that old: no more audit
    assert await world.raw["audit_events"].count_documents({"action": "sessions.expired"}) == 1


async def test_an_org_that_is_not_active_is_left_alone(
    services: Services, world: World, old: Old
) -> None:
    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"status": "suspended"}})
    assert await lifecycle.expire(services, expire_doc(world)) is True
    assert await old.exists(old.expired) and len(old.objects_of(old.expired)) == 2


async def test_a_long_backlog_is_worked_off_in_slices(
    services: Services, world: World, old: Old, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lifecycle, "EXPIRE_BATCH", 1)
    monkeypatch.setattr(lifecycle, "EXPIRE_BUDGET", -1.0)  # out of time after every slice
    runs = [await lifecycle.expire(services, expire_doc(world)) for _ in range(3)]
    assert runs == [False, False, True]  # two sessions to expire, then nothing left
    assert not await old.exists(old.expired) and not await old.exists(old.abandoned)


async def test_objects_go_first_so_a_storage_failure_loses_no_row(
    services: Services,
    world: World,
    old: Old,
    storage: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(key: str) -> None:
        raise RuntimeError("the bucket is down")

    monkeypatch.setattr(storage, "delete", refuse)
    with pytest.raises(JobError, match="storage is unavailable"):
        await lifecycle.expire(services, expire_doc(world))
    assert await old.exists(old.expired) and await old.exists(old.abandoned)
    monkeypatch.undo()
    assert await lifecycle.expire(services, expire_doc(world)) is True  # the retry finishes it
    assert not await old.exists(old.expired)


# --- sessions that never ended -----------------------------------------------------------------------------


async def test_the_sweep_waits_as_long_as_a_late_end_is_still_accepted() -> None:
    assert lifecycle.ABANDON_GRACE == sdk.END_GRACE


async def test_a_session_past_its_deadline_and_grace_is_abandoned_and_its_recording_is_finalised(
    services: Services, world: World, storage: MemoryStorage, clock: ManualClock
) -> None:
    a = world.a
    live, other_project = a.session_ids[0], a.session2_id  # both active, deadline NOW + 180 s
    deadline = NOW + timedelta(seconds=180)
    clock.set(deadline + lifecycle.ABANDON_GRACE - timedelta(seconds=1))
    assert await lifecycle.abandon_stale(services, clock.now()) == 0  # still inside the grace
    clock.advance(seconds=2)
    # the sweep is across tenants: alpha's two live sessions and bravo's two
    assert await lifecycle.abandon_stale(services, clock.now()) == 4
    for session_id in (live, other_project):
        row = await world.raw["sessions"].find_one({"_id": session_id})
        assert (row["status"], row["ended_at"]) == ("abandoned", deadline)
    assert (await world.raw["sessions"].find_one({"_id": a.session_ids[1]}))["status"] == "ended"
    jobs = await world.raw["jobs"].find({"kind": "finalize", "org_id": a.org_id}).to_list(None)
    assert sorted(j["session_id"] for j in jobs) == sorted([live, other_project])
    assert all(
        j["next_attempt_at"] == clock.now() for j in jobs
    )  # no upload link is still open: now
    assert {(j["org_id"], j["project_id"]) for j in jobs} == {
        (a.org_id, a.project_id),
        (a.org_id, a.project2_id),
    }
    assert await lifecycle.abandon_stale(services, clock.now()) == 0  # and only once
    assert await world.raw["jobs"].count_documents({}) == 4

    prefix = f"{a.org_id}/{a.project_id}/{live}"
    storage.objects[f"{prefix}/media/000000.webm"] = (b"partial", "video/webm")
    worker = worker_for(services)
    while await worker.run_once():  # all four finalize jobs
        pass
    final = (await world.raw["sessions"].find_one({"_id": live}))["final"]
    assert (
        final["media"]["bytes"] == 7
        and storage.objects[f"{prefix}/final/media.webm"][0] == b"partial"
    )


async def test_the_sweep_never_touches_a_session_that_ended_in_time(
    services: Services, world: World, clock: ManualClock
) -> None:
    clock.advance(days=3)
    await world.raw["sessions"].update_many({}, {"$set": {"status": "ended"}})
    assert await lifecycle.abandon_stale(services, clock.now()) == 0


# --- deleting an organisation ------------------------------------------------------------------------------


async def delete(
    client: httpx.AsyncClient, world: World, token: str, **body: Any
) -> httpx.Response:
    slug = (await world.raw["orgs"].find_one({"_id": world.a.org_id}))["slug"]
    return await client.request(
        "DELETE", org_url(world), json=body or {"confirm": slug}, headers=bearer(token)
    )


async def test_the_owner_deletes_the_org_and_it_is_hidden_at_once_and_purged_after_the_grace(
    client: httpx.AsyncClient, world: World
) -> None:
    response = await delete(client, world, world.a.token)
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "deleting" and set(body) == {"status", "purgeAfter"}
    assert datetime.fromisoformat(body["purgeAfter"]) == NOW + lifecycle.DELETION_GRACE
    row = await world.raw["orgs"].find_one({"_id": world.a.org_id})
    assert (row["status"], row["deleting_at"]) == ("deleting", NOW)
    event = await world.raw["audit_events"].find_one({"action": "org.deletion_requested"})
    assert event["actor"] == {"type": "user", "id": world.a.user_id}
    assert event["meta"] == {"purge_after": NOW + lifecycle.DELETION_GRACE}
    # nobody sees it any more, the owner included, and asking again is a 404 too
    assert_error(await client.get(org_url(world), headers=bearer(world.a.token)), 404, "not_found")
    assert_error(await delete(client, world, world.a.token), 404, "not_found")
    assert (await world.raw["orgs"].find_one({"_id": world.b.org_id}))["status"] == "active"


async def test_deleting_needs_the_orgs_slug_typed_and_changes_nothing_without_it(
    client: httpx.AsyncClient, world: World
) -> None:
    for body in (
        {},
        {"confirm": "wrong"},
        {"confirm": None},
        {"confirm": 5},
        {"confirm": "ORG-ALPHA"},
    ):
        response = await delete(client, world, world.a.token, **(body or {"x": 1}))
        assert_error(response, 422, "confirmation_mismatch")
    assert (await world.raw["orgs"].find_one({"_id": world.a.org_id}))["status"] == "active"
    assert (
        await world.raw["audit_events"].count_documents({"action": "org.deletion_requested"}) == 0
    )


async def test_only_a_signed_in_owner_may_delete_the_org(
    client: httpx.AsyncClient, world: World
) -> None:
    admin = await add_member(world.raw, world.a, "admin")
    member = await add_member(world.raw, world.a, "member")
    assert_error(await delete(client, world, admin.token), 403, "forbidden")
    assert_error(await delete(client, world, member.token), 403, "forbidden")
    assert_error(
        await delete(client, world, world.b.token), 404, "not_found"
    )  # another org's owner
    slug = (await world.raw["orgs"].find_one({"_id": world.a.org_id}))["slug"]
    assert_error(
        await client.request("DELETE", org_url(world), json={"confirm": slug}),
        401,
        "unauthenticated",
    )
    made = await client.post(
        org_url(world, "/tokens"),
        json={"name": "ci", "scopes": ["org:write"]},
        headers=bearer(world.a.token),
    )
    assert_error(await delete(client, world, made.json()["token"]), 403, "session_required")
    assert (await world.raw["orgs"].find_one({"_id": world.a.org_id}))["status"] == "active"


async def test_a_suspended_org_cannot_be_deleted_by_its_owner(
    client: httpx.AsyncClient, world: World
) -> None:
    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"status": "suspended"}})
    assert_error(await delete(client, world, world.a.token), 403, "org_suspended")


# --- asking for the work, and the purge itself ---------------------------------------------------------------


async def request_deletion(client: httpx.AsyncClient, world: World) -> None:
    assert (await delete(client, world, world.a.token)).status_code == 202


async def test_a_purge_is_queued_only_once_the_grace_is_over_and_once_a_day(
    client: httpx.AsyncClient, services: Services, world: World, clock: ManualClock
) -> None:
    await request_deletion(client, world)
    clock.set(NOW + lifecycle.DELETION_GRACE - timedelta(seconds=1))
    assert await lifecycle.queue_purges(services, clock.now()) == 0
    clock.advance(seconds=1)
    assert await lifecycle.queue_purges(services, clock.now()) == 1
    assert await lifecycle.queue_purges(services, clock.now()) == 0  # asked again: queued once
    job = await world.raw["jobs"].find_one({"kind": "purge_org"})
    assert job["org_id"] == world.a.org_id and job["key"].startswith(f"purge_org:{world.a.org_id}:")
    clock.advance(days=1)  # a purge that failed for good is asked for again tomorrow
    assert await lifecycle.queue_purges(services, clock.now()) == 1


async def test_the_scheduler_asks_for_expiry_once_a_day_for_every_active_org(
    services: Services, world: World, clock: ManualClock
) -> None:
    await world.raw["sessions"].update_many({}, {"$set": {"status": "ended"}})  # nothing to abandon
    scheduler = lifecycle.Scheduler(services)
    assert await scheduler.tick() == 2  # alpha and bravo
    assert await scheduler.tick() == 0
    assert sorted(
        j["org_id"] for j in await world.raw["jobs"].find({"kind": "expire"}).to_list(None)
    ) == [
        world.a.org_id,
        world.b.org_id,
    ]
    await world.raw["orgs"].update_one({"_id": world.b.org_id}, {"$set": {"status": "suspended"}})
    clock.advance(days=1)
    assert await scheduler.tick() == 1  # a new day, and only the org that is active
    assert await world.raw["jobs"].count_documents({"kind": "expire"}) == 3


async def test_the_worker_asks_for_lifecycle_work_every_few_minutes_and_survives_a_failure(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = worker_for(services)
    calls: list[int] = []

    async def tick() -> int:
        calls.append(1)
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(worker._scheduler, "tick", tick)
    await worker._tick()  # raises inside, and is logged, not raised
    await worker._tick()  # not yet again
    assert len(calls) == 1
    worker._next_tick = 0.0
    await worker._tick()
    assert len(calls) == 2


async def test_a_deleted_org_is_purged_by_the_worker_and_nothing_of_another_is(
    client: httpx.AsyncClient,
    services: Services,
    world: World,
    storage: MemoryStorage,
    clock: ManualClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    a, b = world.a, world.b
    for org in (a, b):
        for project in (org.project_id, org.project2_id):
            storage.objects[f"{org.org_id}/{project}/ses_1/media/000000.webm"] = (b"x", "x")
            storage.objects[f"{org.org_id}/{project}/ses_1/final/events.json.gz"] = (b"x", "x")
    bravo_before = await services.mongo.org(b.org).count_all()
    await request_deletion(client, world)
    clock.advance(days=7, seconds=1)
    scheduler = lifecycle.Scheduler(services)
    assert await scheduler.tick() >= 1  # the purge, and bravo's expiry job
    worker = worker_for(services)

    with caplog.at_level(logging.INFO, logger="showbug.jobs"):
        while await worker.run_once():
            pass

    assert set((await services.mongo.org(a.org).count_all()).values()) == {
        0
    }  # every row of alpha's, its org row too
    assert not [k for k in storage.objects if k.startswith(a.org_id + "/")]
    assert len([k for k in storage.objects if k.startswith(b.org_id + "/")]) == 4
    bravo_after = await services.mongo.org(b.org).count_all()
    # the same rows as before (the jobs the sweep queued for bravo are the only difference)
    assert {k: v for k, v in bravo_after.items() if k != "jobs"} == {
        k: v for k, v in bravo_before.items() if k != "jobs"
    }
    outcomes = [r.getMessage() for r in caplog.records if r.name == "showbug.jobs"]
    assert any('"kind": "purge_org"' in m and '"outcome": "done"' in m for m in outcomes), outcomes


async def test_an_operator_brings_the_org_back_during_the_grace_and_the_purge_then_does_nothing(
    client: httpx.AsyncClient,
    services: Services,
    world: World,
    storage: MemoryStorage,
    clock: ManualClock,
) -> None:
    key = f"{world.a.org_id}/{world.a.project_id}/ses_1/media/000000.webm"
    storage.objects[key] = (b"x", "x")
    await request_deletion(client, world)
    clock.advance(days=7, seconds=1)
    assert await lifecycle.queue_purges(services, clock.now()) == 1  # queued, and then...
    assert await lifecycle.cancel_deletion(services, world.a.org_id) is True
    row = await world.raw["orgs"].find_one({"_id": world.a.org_id})
    assert row["status"] == "active" and "deleting_at" not in row
    event = await world.raw["audit_events"].find_one({"action": "org.deletion_cancelled"})
    assert event["actor"] == {"type": "operator", "id": "cli"}
    worker = worker_for(services)
    assert await worker.run_once()  # ...the job finds an active org and leaves it alone
    assert (
        key in storage.objects
        and (await world.raw["jobs"].find_one({"kind": "purge_org"}))["status"] == "succeeded"
    )
    assert (
        await lifecycle.cancel_deletion(services, world.a.org_id) is False
    )  # not waiting to be purged
    clock.set(NOW)  # the owner's dashboard token lasts a week: it has not expired in this story
    assert (await client.get(org_url(world), headers=bearer(world.a.token))).status_code == 200


async def test_a_purge_that_cannot_reach_storage_deletes_no_row_and_finishes_on_the_retry(
    client: httpx.AsyncClient,
    services: Services,
    world: World,
    storage: MemoryStorage,
    clock: ManualClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage.objects[f"{world.a.org_id}/{world.a.project_id}/ses_1/media/000000.webm"] = (b"x", "x")
    await request_deletion(client, world)
    clock.advance(days=7, seconds=1)
    await lifecycle.queue_purges(services, clock.now())

    async def refuse(key: str) -> None:
        raise RuntimeError("the bucket is down")

    monkeypatch.setattr(storage, "delete", refuse)
    worker = worker_for(services)
    assert await worker.run_once()
    job = await world.raw["jobs"].find_one({"kind": "purge_org"})
    assert job["status"] == "pending" and job["last_error"] == "storage is unavailable"
    assert (await world.raw["orgs"].find_one({"_id": world.a.org_id}))[
        "status"
    ] == "deleting"  # found again
    assert await world.raw["sessions"].count_documents({"org_id": world.a.org_id}) > 0

    monkeypatch.undo()
    clock.set(job["next_attempt_at"])
    assert await worker.run_once()
    assert await world.raw["orgs"].count_documents({"_id": world.a.org_id}) == 0
    assert not [k for k in storage.objects if k.startswith(world.a.org_id + "/")]


# --- the kill switch, and the settings -----------------------------------------------------------------------


async def test_with_the_switch_off_the_worker_asks_for_nothing_and_a_queued_job_deletes_nothing(
    services: Services, world: World, old: Old, storage: MemoryStorage, clock: ManualClock
) -> None:
    off = replace(services, settings=replace(services.settings, lifecycle=False))
    worker = worker_for(off)
    asked: list[int] = []

    async def tick() -> int:
        asked.append(1)
        return 0

    worker._scheduler.tick = tick  # type: ignore[method-assign]
    await worker._tick()
    assert asked == []

    key = f"{world.a.org_id}/{world.a.project_id}/ses_1/media/000000.webm"
    storage.objects[key] = (b"x", "x")
    await world.raw["orgs"].update_one(
        {"_id": world.b.org_id}, {"$set": {"status": "deleting", "deleting_at": NOW - 30 * DAY}}
    )
    for job in (expire_doc(world), {**purge_job_doc(world.b.org_id)}):
        with pytest.raises(JobError, match="switched off"):
            await (lifecycle.expire if job["kind"] == "expire" else lifecycle.purge_org)(off, job)
    assert await old.exists(old.expired) and len(old.objects_of(old.expired)) == 2
    assert await world.raw["orgs"].count_documents({"_id": world.b.org_id}) == 1

    # a job queued before the switch goes back to the queue with its reason, and runs once it is on
    await put_job(world, expire_job(world.a.org_id, NOW))
    while await worker.run_once():  # the seeded deliveries first, then the job
        pass
    row = await world.raw["jobs"].find_one({"kind": "expire"})
    assert row["status"] == "pending" and row["last_error"] == "lifecycle jobs are switched off"
    clock.set(row["next_attempt_at"])
    while await worker_for(services).run_once():
        pass
    assert (await world.raw["jobs"].find_one({"kind": "expire"}))["status"] == "succeeded"
    assert not await old.exists(old.expired)


def purge_job_doc(org_id: str) -> dict[str, Any]:
    from app.tenancy.jobs import purge_job

    return {**purge_job(org_id, NOW), "org_id": org_id}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, True),
        ("", True),
        ("on", True),
        ("yes", True),
        ("off", False),
        (" OFF ", False),
        ("0", False),
        ("false", False),
        ("no", False),
    ],
)
def test_the_lifecycle_switch_is_on_unless_the_environment_says_off(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: bool
) -> None:
    monkeypatch.setattr(
        config, "load_dotenv", lambda *_a, **_k: None
    )  # never a developer's own .env
    monkeypatch.delenv("LIFECYCLE", raising=False)
    if value is not None:
        monkeypatch.setenv("LIFECYCLE", value)
    assert Settings.from_env().lifecycle is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, False), ("", False), ("off", False), ("on", True), ("1", True), ("TRUE", True)],
)
def test_direct_playback_is_off_unless_the_environment_turns_it_on(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: bool
) -> None:
    monkeypatch.setattr(config, "load_dotenv", lambda *_a, **_k: None)
    monkeypatch.delenv("PLAYBACK_DIRECT", raising=False)
    if value is not None:
        monkeypatch.setenv("PLAYBACK_DIRECT", value)
    assert Settings.from_env().playback_direct is expected
