"""
Properties of the guarded views that a behavioural test cannot see: what is sent to the server (row
limits, how many commands a retry costs, the order a purge deletes in), races that need a second
caller to land at an exact moment, and the rules of collections that no real spec exercises yet.

Same setup as tests/test_db_scoped.py: a real MongoDB, two seeded tenants, the raw driver as ground
truth, and the command spy reading what PyMongo puts on the wire.
"""

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from mongo_spy import CommandSpy
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import DuplicateKeyError
from tenancy_kit import NOW, World, session_doc, sha, usage_doc, usage_id

from app.db import (
    SPECS,
    DuplicateKey,
    IdentityCollection,
    ScopedCollection,
    TenancyViolation,
    WriteResult,
)
from app.db.guards import MAX_LIMIT

type Doc = dict[str, Any]

BUCKET = "2026102514"


# --- a quota counter, spent the way the API will spend it -----------------------------------------


def first_use() -> Doc:
    """The fields a counter is born with: written only by the call that creates it."""
    return {
        "kind": "session_hour",
        "bucket": BUCKET,
        "subject": "",
        "expires_at": NOW + timedelta(hours=2),
    }


async def spend_with_update(counters: ScopedCollection, counter_id: str, limit: int) -> object:
    """
    One slot of a quota. Under the limit the filter matches and the counter goes up; at the limit it
    misses, the upsert tries to insert, and the row already there makes that a duplicate key.
    """
    return await counters.update_one(
        {"_id": counter_id, "count": {"$lt": limit}},
        {"$inc": {"count": 1}, "$setOnInsert": first_use()},
        upsert=True,
    )


async def spend_with_claim(counters: ScopedCollection, counter_id: str, limit: int) -> object:
    return await counters.find_one_and_update(
        {"_id": counter_id, "count": {"$lt": limit}},
        {"$inc": {"count": 1}, "$setOnInsert": first_use()},
        upsert=True,
    )


SPENDERS = [
    pytest.param("update", spend_with_update, id="update_one"),
    pytest.param("findAndModify", spend_with_claim, id="find_one_and_update"),
]


def counter_of(world: World) -> str:
    return usage_id(world.a.project_id, "session_hour", BUCKET, "")


async def stored_count(world: World) -> int:
    row = await world.raw["usage_counters"].find_one({"_id": counter_of(world)})
    return int(row["count"])


# --- bounded reads reach the server as bounded reads ----------------------------------------------


async def test_the_row_limit_is_sent_to_the_server(world: World, spy: CommandSpy) -> None:
    """Cutting the list after the fact would still make the server find, and send, every row."""
    a = world.a
    identity = world.mongo.identity()
    spy.reset()

    await world.mongo.org(a.org).coll("sessions").find({}, limit=3)
    await world.mongo.project(a.project).coll("sessions").find({}, limit=2, sort=[("_id", 1)])
    await identity.coll("users").find({"email_lc": a.email.lower()}, limit=7)
    await identity.coll("auth_tokens").find({"user_id": a.user_id}, limit=4)

    finds = [(e.collection, e.limit) for e in spy.on(world.mongo.db_name) if e.command == "find"]
    assert finds == [("sessions", 3), ("sessions", 2), ("users", 7), ("auth_tokens", 4)]


async def test_an_identity_scan_is_bounded_and_cannot_be_sorted_by_a_secret(world: World) -> None:
    a = world.a
    users = world.mongo.identity().coll("users")
    tokens = world.mongo.identity().coll("auth_tokens")
    owner = {"_id": a.user_id}

    with pytest.raises(TypeError):
        await users.find(owner)  # type: ignore[call-arg]
    for limit in (0, -1, MAX_LIMIT + 1, True, None, "5", 1.0):
        with pytest.raises(TenancyViolation):
            await users.find(owner, limit=limit)  # type: ignore[arg-type]
    for limit in (1, MAX_LIMIT):
        assert len(await users.find(owner, limit=limit)) == 1

    by_age = [("created_at", 1)]
    assert [t["_id"] for t in await tokens.find({"user_id": a.user_id}, limit=5, sort=by_age)] == [
        sha(a.token)
    ]  # the control: a plain sort is fine
    for sort in (
        [("password_hash", 1)],  # a secret
        [("password_hash.x", 1)],  # inside a secret
        [("$natural", 1)],
        [("created_at", 2)],
        [("created_at", True)],
        [("created_at",)],
        [("created_at", 1, 1)],
        "created_at",
    ):
        with pytest.raises(TenancyViolation):
            await users.find(owner, limit=5, sort=sort)  # type: ignore[arg-type]


async def test_an_aggregate_cannot_return_more_than_the_read_limit(world: World) -> None:
    a = world.a
    await world.raw["sessions"].insert_many(
        [session_doc(a.org_id, a.project_id, f"ses_alpha_bulk{i}") for i in range(MAX_LIMIT)]
    )
    stored = await world.raw["sessions"].count_documents({"org_id": a.org_id})
    assert stored == MAX_LIMIT + 4  # more than a read may return, so the cap has something to cut
    sessions = world.mongo.org(a.org).coll("sessions")

    assert len(await sessions.aggregate([{"$sort": {"_id": 1}}])) == MAX_LIMIT
    assert len(await sessions.aggregate([{"$limit": 10}])) == 10
    # The cap bounds what comes back, not what a pipeline may compute: the server counts them all.
    assert await sessions.aggregate([{"$count": "n"}]) == [{"n": stored}]


# --- quota counters: the retry costs one more command, and only where it is safe ------------------


@pytest.mark.parametrize(("command", "spend"), SPENDERS)
async def test_a_counter_at_its_limit_is_refused_after_exactly_one_retry(
    world: World, spy: CommandSpy, command: str, spend: Callable[..., Awaitable[object]]
) -> None:
    counters = world.mongo.project(world.a.project).coll("usage_counters")
    for taken in (1, 2, 3):  # the control: slots up to the limit are given out
        await spend(counters, counter_of(world), 3)
        assert await stored_count(world) == taken

    spy.reset()
    with pytest.raises(DuplicateKey) as refused:
        await spend(counters, counter_of(world), 3)
    assert (refused.value.collection, refused.value.index) == ("usage_counters", "_id_")
    sent = [e for e in spy.on(world.mongo.db_name) if e.command == command]
    assert len(sent) == 2  # the attempt and one retry, not a loop and not a single shot
    assert await stored_count(world) == 3  # the refused call spent nothing


@pytest.mark.parametrize(("command", "spend"), SPENDERS)
async def test_inside_a_transaction_a_refused_counter_is_not_retried(
    world: World, spy: CommandSpy, command: str, spend: Callable[..., Awaitable[object]]
) -> None:
    """
    The server aborts a transaction on a duplicate key. A second command in it would be answered
    with a transient error, and Mongo.transaction() would run the whole callback again.
    """
    a = world.a
    await world.raw["usage_counters"].insert_one(
        usage_doc(a.org_id, a.project_id, bucket=BUCKET, count=3)
    )
    runs = 0

    async def at_the_limit(tx: Any) -> None:
        nonlocal runs
        runs += 1
        if runs > 1:  # fail on the first re-run: otherwise the driver keeps re-running for minutes
            raise AssertionError("the transaction callback was run again")
        await spend(tx.project(a.project).coll("usage_counters"), counter_of(world), 3)

    spy.reset()
    with pytest.raises(DuplicateKey) as refused:
        await world.mongo.transaction(at_the_limit)
    assert refused.value.index == "_id_"
    assert runs == 1
    sent = [e for e in spy.on(world.mongo.db_name) if e.command == command]
    assert [e.in_transaction for e in sent] == [True]


async def test_a_unique_violation_without_an_upsert_is_raised_at_once(
    world: World, spy: CommandSpy
) -> None:
    a = world.a
    projects = world.mongo.org(a.org).coll("projects")
    first = await world.raw["projects"].find_one({"_id": a.project_id})
    change = {"$set": {"slug": first["slug"]}}  # project 2 takes project 1's slug
    spy.reset()

    with pytest.raises(DuplicateKey) as by_update:
        await projects.update_one({"_id": a.project2_id}, change)
    assert by_update.value.index == "org_slug_unique"
    with pytest.raises(DuplicateKey):
        await projects.find_one_and_update({"_id": a.project2_id}, change)

    sent = [
        e.command for e in spy.on(world.mongo.db_name) if e.command in {"update", "findAndModify"}
    ]
    assert sent == ["update", "findAndModify"]  # each tried once: only an upsert race is retried


def losing_the_first_try(
    real: Callable[..., Awaitable[Any]], rival: Callable[[], Awaitable[None]], tries: list[None]
) -> Callable[..., Awaitable[Any]]:
    """
    A driver method whose first call loses an upsert race: the rival's insert lands between our "no
    such row" and our insert, so the server answers with a duplicate key. Later calls are real.
    """

    async def flaky(self: Any, *args: Any, **kwargs: Any) -> Any:
        tries.append(None)
        if len(tries) == 1:
            await rival()
            raise DuplicateKeyError(
                "E11000 duplicate key error collection: db.usage_counters "
                'index: _id_ dup key: { _id: "x" }',
                11000,
                {},
            )
        return await real(self, *args, **kwargs)

    return flaky


async def test_a_lost_upsert_race_is_retried_as_an_ordinary_update(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = world.a
    counters = world.mongo.project(a.project).coll("usage_counters")
    tries: list[None] = []

    async def rival() -> None:
        await world.raw["usage_counters"].insert_one(
            usage_doc(a.org_id, a.project_id, bucket=BUCKET, count=1)
        )

    monkeypatch.setattr(
        AsyncCollection,
        "update_one",
        losing_the_first_try(AsyncCollection.update_one, rival, tries),
    )
    result = await spend_with_update(counters, counter_of(world), 100)
    assert len(tries) == 2
    assert result == WriteResult(
        matched=1, modified=1, upserted_id=None
    )  # it updated, not inserted
    assert await stored_count(world) == 2  # the rival's increment and ours: neither was lost


async def test_a_lost_claim_race_is_retried_as_an_ordinary_update(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = world.a
    counters = world.mongo.project(a.project).coll("usage_counters")
    tries: list[None] = []

    async def rival() -> None:
        await world.raw["usage_counters"].insert_one(
            usage_doc(a.org_id, a.project_id, bucket=BUCKET, count=1)
        )

    monkeypatch.setattr(
        AsyncCollection,
        "find_one_and_update",
        losing_the_first_try(AsyncCollection.find_one_and_update, rival, tries),
    )
    row = await spend_with_claim(counters, counter_of(world), 100)
    assert len(tries) == 2
    assert isinstance(row, dict) and row["count"] == 2
    assert await stored_count(world) == 2


async def test_concurrent_first_uses_of_a_limited_counter_lose_no_increment(world: World) -> None:
    """
    The same race on a real server. The filter has a condition besides the _id, so MongoDB does not
    retry the lost insert itself and the retry in the data layer is what makes this come out right.
    """
    counters = world.mongo.project(world.a.project).coll("usage_counters")

    results = await asyncio.gather(
        *(spend_with_update(counters, counter_of(world), 100) for _ in range(25))
    )

    assert await stored_count(world) == 25
    assert [r.upserted_id for r in results if isinstance(r, WriteResult)].count(
        counter_of(world)
    ) == 1


# --- results and ordering -------------------------------------------------------------------------


async def test_update_many_reports_what_matched_and_what_changed(world: World) -> None:
    sessions = world.mongo.project(world.a.project).coll("sessions")
    end_all = {"$set": {"status": "ended"}}

    assert await sessions.update_many({}, end_all) == WriteResult(matched=3, modified=1)
    assert await sessions.update_many({}, end_all) == WriteResult(matched=3, modified=0)
    assert await sessions.update_many({"_id": "ses_nope"}, end_all) == WriteResult(0, 0)


async def test_a_claim_takes_rows_in_the_order_it_asked_for(world: World) -> None:
    a = world.a
    earlier, later = a.session_ids[1], a.session_ids[2]  # the two ended sessions, both pending
    for session_id, minutes in ((earlier, 1), (later, 2)):
        await world.raw["sessions"].update_one(
            {"_id": session_id}, {"$set": {"ended_at": NOW + timedelta(minutes=minutes)}}
        )
    sessions = world.mongo.org(a.org).coll("sessions")
    pending, claim = {"ticket_status": "pending"}, {"$set": {"ticket_status": "creating"}}

    newest = await sessions.find_one_and_update(pending, claim, sort=[("ended_at", -1)])
    assert newest is not None and newest["_id"] == later
    oldest = await sessions.find_one_and_update(pending, claim, sort=[("ended_at", 1)])
    assert oldest is not None and oldest["_id"] == earlier
    assert await sessions.find_one_and_update(pending, claim, sort=[("ended_at", 1)]) is None


async def test_a_claim_checks_its_sort_before_it_writes(world: World) -> None:
    a = world.a
    sessions = world.mongo.org(a.org).coll("sessions")
    pending, claim = {"ticket_status": "pending"}, {"$set": {"ticket_status": "creating"}}

    for sort in (
        [("session_token_hash", 1)],  # a secret
        [("$natural", 1)],
        [("ended_at", 2)],
        [("ended_at", True)],
        [("ended_at",)],
        "ended_at",
    ):
        with pytest.raises(TenancyViolation):
            await sessions.find_one_and_update(pending, claim, sort=sort)  # type: ignore[arg-type]
    waiting = {"org_id": a.org_id, "ticket_status": "pending"}
    assert (
        await world.raw["sessions"].count_documents(waiting) == 2
    )  # the refused calls claimed none

    got = await sessions.find_one_and_update(pending, claim, sort=[("ended_at", 1)])
    assert got is not None  # the control: a valid sort claims


# --- identity updates -----------------------------------------------------------------------------


async def test_an_identity_update_cannot_write_an_immutable_field_even_with_set_on_insert(
    world: World,
) -> None:
    a = world.a
    identity = world.mongo.identity()
    users, tokens = identity.coll("users"), identity.coll("auth_tokens")
    later = NOW + timedelta(days=30)

    cases = (
        (users, {"_id": a.user_id}, "created_at", NOW),
        (tokens, {"_id": sha(a.token)}, "expires_at", later),
    )
    for collection, key, field, value in cases:
        for operator in ("$set", "$setOnInsert"):  # the second is only for the insert of an upsert
            with pytest.raises(TenancyViolation, match="immutable"):
                await collection.update_one(key, {operator: {field: value}})
    stored = await world.raw["auth_tokens"].find_one({"_id": sha(a.token)})
    assert stored["expires_at"] == NOW + timedelta(days=7)

    renamed = await users.update_one({"_id": a.user_id}, {"$set": {"name": "Renamed"}})
    assert renamed.modified == 1  # the control: a mutable field changes


async def test_an_identity_update_cannot_write_a_system_only_field(world: World) -> None:
    """
    No real identity collection has a system-only field today, so this one is given one: the rule
    must hold the day the first appears, and a rule nobody exercises is a rule nobody notices break.
    """
    a = world.a
    spec = dataclasses.replace(SPECS["users"], system_only=frozenset({"status"}))
    users = IdentityCollection(world.raw["users"], spec, "idn", None)

    with pytest.raises(TenancyViolation, match="immutable"):
        await users.update_one({"_id": a.user_id}, {"$set": {"status": "disabled"}})
    stored = await world.raw["users"].find_one({"_id": a.user_id})
    assert stored["status"] == "active"
    assert (await users.update_one({"_id": a.user_id}, {"$set": {"name": "Renamed"}})).modified == 1


# --- a purge deletes children before their parents ------------------------------------------------


async def test_a_purge_deletes_children_before_their_parents(world: World, spy: CommandSpy) -> None:
    """Stopped half way, a purge must never leave rows that point at a parent which is gone."""
    org = world.mongo.org(world.a.org)
    assert await org.mark_deleting()
    spy.reset()

    await org.purge_all()

    deleted = [e.collection for e in spy.on(world.mongo.db_name) if e.command == "delete"]
    assert sorted(deleted) == sorted(
        [
            "usage_counters",
            "email_jobs",
            "jobs",
            "idempotency_keys",
            "api_tokens",
            "deliveries",
            "oauth_states",
            "destinations",
            "connections",
            "share_links",
            "sessions",
            "project_keys",
            "invites",
            "saved_views",
            "memberships",
            "audit_events",
            "projects",
            "orgs",
        ]
    )  # each collection once, nothing else
    assert deleted[-1] == "orgs"
    children_of_projects = (
        "usage_counters",
        "deliveries",
        "destinations",
        "share_links",
        "sessions",
        "project_keys",
        "audit_events",
    )
    assert deleted.index("share_links") < deleted.index("sessions")  # a link points at its session
    assert deleted.index("destinations") < deleted.index(
        "connections"
    )  # a destination points at one
    assert deleted.index("projects") > max(deleted.index(name) for name in children_of_projects)
