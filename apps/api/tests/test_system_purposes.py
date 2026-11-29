"""
The system purposes (app/db/system_access.py) are the only way to read or write without a tenant's scope, so
each one is a narrow grant: named collections, named operations, and for each operation the fields its filter
must pin to an exact string. The app's own callers use the grants they need; this checks the refusals, for every
purpose in the registry, and the guards no registered purpose reaches today: an empty write filter where any row
may be changed, a change to an append-only collection, and deletes.
"""

from collections.abc import Awaitable
from typing import Any

import pytest
from tenancy_kit import NOW, World, audit_doc, invite_doc

from app.db import TenancyViolation
from app.db.specs import SPECS
from app.db.system_access import (
    ANY,
    COUNT,
    DELETE_MANY,
    DELETE_ONE,
    FIND,
    FIND_ONE,
    FIND_ONE_AND_UPDATE,
    INSERT_ONE,
    OPERATIONS,
    PURPOSES,
    UPDATE_MANY,
    UPDATE_ONE,
    SystemCollection,
    SystemDb,
    _purpose,
    keyed,
    purpose_named,
)
from app.state import Services

WRITES = (UPDATE_ONE, UPDATE_MANY, FIND_ONE_AND_UPDATE)


def _call(coll: SystemCollection, op: str, filter_: dict[str, Any]) -> Awaitable[Any]:
    """`op` on `coll` with `filter_` and otherwise harmless arguments."""
    if op == FIND:
        return coll.find(filter_, limit=1)
    if op == COUNT:
        return coll.count(filter_)
    if op == INSERT_ONE:
        return coll.insert_one({"_id": "x_never_written"})
    if op in WRITES:
        return getattr(coll, op)(filter_, {"$set": {"updated_at": NOW}})
    return getattr(coll, op)(filter_)  # find_one, delete_one, delete_many


@pytest.mark.parametrize("name", sorted(PURPOSES))
async def test_a_purpose_opens_only_the_collections_it_was_granted(
    services: Services, name: str
) -> None:
    system = services.mongo.system(name)
    assert system.purpose is PURPOSES[name]
    granted = set(PURPOSES[name].grant)
    for collection in sorted(set(SPECS) - granted):
        with pytest.raises(TenancyViolation, match="may not use"):
            system.coll(collection)
    for collection in granted:
        system.coll(collection)


@pytest.mark.parametrize("name", sorted(PURPOSES))
async def test_a_purpose_runs_only_the_operations_it_was_granted(
    services: Services, name: str
) -> None:
    system = services.mongo.system(name)
    for collection, ops in PURPOSES[name].grant.items():
        coll = system.coll(collection)
        for op in sorted(OPERATIONS - set(ops)):
            with pytest.raises(TenancyViolation, match=f"may not {op} on"):
                await _call(coll, op, {"_id": "x"})


@pytest.mark.parametrize("name", sorted(PURPOSES))
async def test_a_keyed_grant_refuses_a_filter_that_does_not_pin_every_key(
    services: Services, name: str
) -> None:
    system = services.mongo.system(name)
    for collection, ops in PURPOSES[name].grant.items():
        coll = system.coll(collection)
        for op, keys in ops.items():
            if not keys or op == INSERT_ONE:
                continue
            pinned = {key: "x" for key in keys}
            refused = [
                *({k: v for k, v in pinned.items() if k != left_out} for left_out in keys),
                {**pinned, keys[0]: ""},
                {**pinned, keys[0]: {"$ne": "x"}},
                {**pinned, keys[0]: {"$in": ["x", "y"]}},
                {**pinned, keys[0]: 1},
            ]
            for filter_ in refused:
                with pytest.raises(TenancyViolation):
                    await _call(coll, op, filter_)


def test_an_unknown_purpose_is_refused() -> None:
    with pytest.raises(TenancyViolation, match="unknown system purpose"):
        purpose_named("everything")


def test_a_purpose_is_checked_when_it_is_declared() -> None:
    with pytest.raises(ValueError, match="at least one field"):
        keyed()
    with pytest.raises(ValueError, match="unknown collection"):
        _purpose("x", "a typo", userz={FIND_ONE: keyed("_id")})
    with pytest.raises(ValueError, match="unknown operations"):
        _purpose("x", "a typo", users={"drop": keyed("_id")})


async def test_a_write_needs_a_filter_even_where_any_row_may_be_changed(world: World) -> None:
    scan = _purpose(
        "test_scan",
        "Reads and writes any org.",
        orgs={FIND: ANY, UPDATE_MANY: ANY, DELETE_MANY: ANY},
    )
    orgs = SystemDb(world.raw, scan, None).coll("orgs")
    assert len(await orgs.find({}, limit=10)) == 2  # a read may scan
    with pytest.raises(TenancyViolation, match="a write needs a filter"):
        await orgs.update_many({}, {"$set": {"updated_at": NOW}})
    with pytest.raises(TenancyViolation, match="a write needs a filter"):
        await orgs.delete_many({})
    assert await world.raw["orgs"].count_documents({}) == 2


async def test_an_append_only_collection_cannot_be_changed_even_by_a_grant(world: World) -> None:
    event = audit_doc(world.a.org_id, _id="aud_kept")
    await world.raw["audit_events"].insert_one(event)
    grant = {op: keyed("_id") for op in (*WRITES, DELETE_ONE, DELETE_MANY)}
    rewrite = _purpose("test_rewrite_history", "Changes the audit log.", audit_events=grant)
    audit = SystemDb(world.raw, rewrite, None).coll("audit_events")
    for op in grant:
        with pytest.raises(TenancyViolation, match="append-only"):
            await _call(audit, op, {"_id": "aud_kept"})
    assert await world.raw["audit_events"].find_one({"_id": "aud_kept"}) == event


async def test_a_granted_delete_removes_only_the_rows_its_filter_pins(world: World) -> None:
    rows = [
        invite_doc(world.b.org_id, "one@example.com", "token-one"),
        invite_doc(world.b.org_id, "two@example.com", "token-two"),
        invite_doc(world.a.org_id, "three@example.com", "token-three"),
    ]
    await world.raw["invites"].insert_many(rows)
    theirs = await world.raw["invites"].count_documents({"org_id": world.b.org_id})
    ours = await world.raw["invites"].count_documents({"org_id": world.a.org_id})
    tidy = _purpose(
        "test_tidy_invites",
        "Removes invites.",
        invites={DELETE_ONE: keyed("_id"), DELETE_MANY: keyed("org_id")},
    )
    invites = SystemDb(world.raw, tidy, None).coll("invites")

    assert await invites.delete_one({"_id": rows[0]["_id"]}) == 1
    assert await invites.delete_one({"_id": rows[0]["_id"]}) == 0
    assert await invites.delete_many({"org_id": world.b.org_id}) == theirs - 1
    assert await world.raw["invites"].count_documents({"org_id": world.b.org_id}) == 0
    assert await world.raw["invites"].count_documents({"org_id": world.a.org_id}) == ours
