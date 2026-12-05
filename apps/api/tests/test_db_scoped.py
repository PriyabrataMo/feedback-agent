"""
The guarded views (app/db/scoped.py) against a real MongoDB, with two tenants in the same database.

Every assertion about what a view refuses sits next to the operation it must still allow, and the
"nothing leaked" checks compare against the raw driver, which bypasses the views. The server's own
`$jsonSchema` validators, indexes and update semantics take part, so a mistake in the views or in
the schema shows up here and not only in production.
"""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from mongo_spy import CommandSpy
from tenancy_kit import (
    NOW,
    TENANT_COLLECTIONS,
    VALID_SCRYPT,
    FakeOrg,
    FakeProject,
    Tenant,
    World,
    auth_token_doc,
    session_doc,
    session_token,
    sha,
    snapshot,
    usage_id,
    user_doc,
)

from app.db import DuplicateKey, SchemaViolation, TenancyViolation, WriteResult
from app.db.scoped import _ORG_ORDER, MAX_TIME_MS

type Doc = dict[str, Any]

MISSING = object()


def dig(doc: Doc, path: str) -> Any:
    cur: Any = doc
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur


def ids(rows: list[Doc]) -> set[str]:
    return {row["_id"] for row in rows}


# --- reads are scoped ---------------------------------------------------------------------------


async def test_an_org_view_reads_only_its_own_rows(world: World) -> None:
    for tenant in (world.a, world.b):
        org = world.mongo.org(tenant.org)
        for name in TENANT_COLLECTIONS:
            rows = await org.coll(name).find({}, limit=100)  # type: ignore[arg-type]
            expected = await world.raw[name].find({"org_id": tenant.org_id}).to_list(None)
            assert rows, f"{name}: the control must not be empty"
            assert ids(rows) == ids(expected), name
            assert {row["org_id"] for row in rows} == {tenant.org_id}, name
        own = await org.coll("orgs").find({}, limit=10)
        assert [row["_id"] for row in own] == [tenant.org_id]


async def test_a_project_view_reads_only_its_own_project(world: World) -> None:
    a, b = world.a, world.b
    p1 = world.mongo.project(a.project)
    p2 = world.mongo.project(a.project2)

    assert ids(await p1.coll("sessions").find({}, limit=50)) == set(a.session_ids)
    assert ids(await p2.coll("sessions").find({}, limit=50)) == {a.session2_id}
    keys = await p1.coll("project_keys").find({}, limit=50)
    assert [key["public_key"] for key in keys] == [a.public_key]

    # The audit log is shared: the org's own view sees both events, a project's view only its own.
    assert len(await world.mongo.org(a.org).coll("audit_events").find({}, limit=50)) == 2
    audit = await p1.coll("audit_events").find({}, limit=50)
    assert [event["project_id"] for event in audit] == [a.project_id]

    foreign = await world.mongo.project(b.project).coll("sessions").find({}, limit=50)
    assert not ids(foreign) & set(a.session_ids)
    assert ids(foreign) == set(b.session_ids)


async def test_another_tenants_id_looks_like_a_missing_one(world: World) -> None:
    a, b = world.a, world.b
    sessions = world.mongo.org(a.org).coll("sessions")
    theirs, missing = b.session_ids[0], "ses_does_not_exist"

    assert await sessions.find_one({"_id": a.session_ids[0]}) is not None  # control
    assert await sessions.find_one({"_id": theirs}) is None
    assert await sessions.find_one({"_id": missing}) is None
    assert await sessions.count({"_id": theirs}) == await sessions.count({"_id": missing}) == 0

    change = {"$set": {"status": "ended"}}
    assert (
        await sessions.update_one({"_id": theirs}, change)
        == await sessions.update_one({"_id": missing}, change)
        == WriteResult(0, 0)
    )
    assert await sessions.delete_one({"_id": theirs}) == await sessions.delete_one({"_id": missing})

    keys = world.mongo.org(a.org).coll("project_keys")
    assert await keys.find_one({"public_key": a.public_key}) is not None  # control
    assert await keys.find_one({"public_key": b.public_key}) is None

    assert (await world.raw["sessions"].find_one({"_id": theirs}))["status"] == "active"


async def test_a_filter_cannot_widen_the_scope(world: World) -> None:
    a, b = world.a, world.b
    sessions = world.mongo.org(a.org).coll("sessions")
    widening = [
        {"$or": [{"status": "active"}, {"status": "ended"}]},
        {"$nor": [{"status": "nothing"}]},
        {"status": {"$ne": "nothing"}},
        {"_id": {"$in": [*a.session_ids, *b.session_ids]}},
        {"$and": [{}, {"status": {"$in": ["active", "ended", "abandoned"]}}]},
    ]
    for filter_ in widening:
        rows = await sessions.find(filter_, limit=100)
        assert rows, filter_
        assert {row["org_id"] for row in rows} == {a.org_id}, filter_
        assert await sessions.count(filter_) == len(rows)

    # naming a scope field is refused even when it is the right value: the scope supplies it
    for filter_ in (
        {"org_id": a.org_id},
        {"org_id": b.org_id},
        {"org_id": {"$in": [a.org_id, b.org_id]}},
        {"$or": [{"org_id": b.org_id}, {"status": "active"}]},
    ):
        with pytest.raises(TenancyViolation):
            await sessions.find(filter_, limit=1)
        with pytest.raises(TenancyViolation):
            await sessions.count(filter_)

    # An org view's own scope is `org_id` alone, so `project_id` is an ordinary field there: it can
    # pick one project out of the org's rows and, because `org_id` is merged in, never reach another
    # org's project.
    assert ids(await sessions.find({"project_id": a.project_id}, limit=100)) == set(a.session_ids)
    assert ids(await sessions.find({"project_id": a.project2_id}, limit=100)) == {a.session2_id}
    assert await sessions.find({"project_id": b.project_id}, limit=100) == []
    assert await sessions.count({"project_id": {"$in": [a.project_id, b.project_id]}}) == 3

    # a project view's scope is both fields, so both are refused there
    project_sessions = world.mongo.project(a.project).coll("sessions")
    for filter_ in (
        {"project_id": a.project_id},
        {"project_id": a.project2_id},
        {"org_id": a.org_id},
        {"$or": [{"project_id": a.project2_id}, {"status": "active"}]},
    ):
        with pytest.raises(TenancyViolation):
            await project_sessions.find(filter_, limit=1)
    assert ids(await project_sessions.find({}, limit=100)) == set(a.session_ids)


async def test_reads_are_bounded(world: World) -> None:
    sessions = world.mongo.org(world.a.org).coll("sessions")
    with pytest.raises(TypeError):
        await sessions.find({})  # type: ignore[call-arg]
    for limit in (0, -1, 1001, True, None, "5"):
        with pytest.raises(TenancyViolation):
            await sessions.find({}, limit=limit)  # type: ignore[arg-type]
    for skip in (-1, True, 1.5):
        with pytest.raises(TenancyViolation):
            await sessions.find({}, limit=1, skip=skip)  # type: ignore[arg-type]

    assert len(await sessions.find({}, limit=1)) == 1
    assert len(await sessions.find({}, limit=100)) == 4
    ordered = await sessions.find({}, limit=100, sort=[("_id", 1)])
    paged = await sessions.find({}, limit=2, skip=2, sort=[("_id", 1)])
    assert [row["_id"] for row in paged] == [row["_id"] for row in ordered][2:]
    assert await sessions.count({}) == 4
    assert await sessions.count({}, limit=2) == 2
    with pytest.raises(TenancyViolation):
        await sessions.count({}, limit=0)


PROJECTIONS = [
    # projection, fields that must be present, fields that must be absent
    (None, ["_id", "status", "prefix"], ["session_token_hash"]),
    ({}, ["_id", "status", "prefix"], ["session_token_hash"]),
    ({"_id": 1}, ["_id"], ["status", "prefix", "session_token_hash"]),
    ({"_id": 0}, ["status", "prefix"], ["_id", "session_token_hash"]),
    ({"status": 1}, ["_id", "status"], ["prefix", "session_token_hash"]),
    ({"status": True}, ["_id", "status"], ["prefix", "session_token_hash"]),
    ({"status": 1, "_id": 0}, ["status"], ["_id", "prefix", "session_token_hash"]),
    ({"status": 0}, ["_id", "prefix"], ["status", "session_token_hash"]),
    ({"_id": 1, "status": 0}, ["_id", "prefix"], ["status", "session_token_hash"]),
    ({"status": 0, "prefix": 0}, ["_id", "org_id"], ["status", "prefix", "session_token_hash"]),
    ({"session_token_hash": 0}, ["_id", "status"], ["session_token_hash"]),
]


@pytest.mark.parametrize(("projection", "present", "absent"), PROJECTIONS, ids=repr)
async def test_every_projection_shape_is_valid_on_the_server_and_hides_the_secret(
    world: World, projection: Any, present: list[str], absent: list[str]
) -> None:
    sessions = world.mongo.org(world.a.org).coll("sessions")
    sid = world.a.session_ids[0]
    one = await sessions.find_one({"_id": sid}, projection=projection)
    many = await sessions.find({"_id": sid}, limit=5, projection=projection)
    claimed = await sessions.find_one_and_update(
        {"_id": sid}, {"$set": {"status": "active"}}, projection=projection
    )
    assert one is not None and claimed is not None and len(many) == 1
    for doc in (one, many[0], claimed):
        assert set(present) <= set(doc), (projection, doc)
        assert not set(absent) & set(doc), (projection, doc)


async def test_a_nested_secret_is_hidden_but_its_neighbours_are_not(world: World) -> None:
    projects = world.mongo.org(world.a.org).coll("projects")
    pid = world.a.project_id
    plain = await projects.find_one({"_id": pid})
    assert plain is not None
    assert plain["sink"] == {"kind": "webhook", "options": {}}

    assert (await projects.find_one({"_id": pid}, projection={"name": 0}) or {})["sink"] == {
        "kind": "webhook",
        "options": {},
    }
    kind_only = await projects.find_one({"_id": pid}, projection={"sink.kind": 1})
    assert kind_only == {"_id": pid, "sink": {"kind": "webhook"}}
    assert (await projects.find_one({"_id": pid}, projection={"sink.secret_enc": 0})) == plain

    for projection in ({"sink": 1}, {"sink.secret_enc": 1}, {"sink": 1, "name": 1}):
        with pytest.raises(TenancyViolation):
            await projects.find_one({"_id": pid}, projection=projection)


# --- aggregation --------------------------------------------------------------------------------


async def test_aggregate_is_scoped_and_runs_after_the_secrets_are_removed(world: World) -> None:
    a, b = world.a, world.b
    sessions = world.mongo.org(a.org).coll("sessions")

    groups = await sessions.aggregate(
        [{"$group": {"_id": "$status", "n": {"$sum": 1}}}, {"$sort": {"_id": 1}}]
    )
    assert groups == [{"_id": "active", "n": 2}, {"_id": "ended", "n": 2}]  # alpha only
    assert await sessions.aggregate([{"$count": "n"}]) == [{"n": 4}]
    project_view = world.mongo.project(a.project).coll("sessions")
    assert await project_view.aggregate([{"$count": "n"}]) == [{"n": 3}]

    # A stage that tries to read the secret finds nothing there: it was removed before the stage ran.
    assert await sessions.aggregate([{"$group": {"_id": "$session_token_hash"}}]) == [{"_id": None}]
    copied = await sessions.aggregate([{"$addFields": {"leak": "$session_token_hash"}}])
    assert len(copied) == 4
    assert all("leak" not in row and "session_token_hash" not in row for row in copied)
    projects = world.mongo.org(a.org).coll("projects")
    assert await projects.aggregate([{"$group": {"_id": "$sink.secret_enc"}}]) == [{"_id": None}]

    for stage in (
        {"$match": {"session_token_hash": {"$gt": ""}}},
        {"$match": {"org_id": b.org_id}},
        {"$lookup": {"from": "sessions", "pipeline": [], "as": "all"}},
        {"$unionWith": "sessions"},
        {"$out": "stolen"},
        {"$merge": {"into": "stolen"}},
        {"$limit": 10_000},
    ):
        with pytest.raises(TenancyViolation):
            await sessions.aggregate([stage])
    assert "stolen" not in await world.raw.list_collection_names()


# --- secrets ------------------------------------------------------------------------------------


async def _secret_cases(world: World) -> list[tuple[str, str, str, Any, Doc]]:
    """(collection, secret path, row id, secret value, a harmless valid update) for alpha."""
    a = world.a
    invite = await world.raw["invites"].find_one({"org_id": a.org_id})
    return [
        (
            "projects",
            "sink.secret_enc",
            a.project_id,
            "v1:secret-of-alpha",
            {"$set": {"name": "n"}},
        ),
        (
            "sessions",
            "session_token_hash",
            a.session_ids[0],
            sha(session_token(a.session_ids[0])),
            {"$set": {"status": "ended"}},
        ),
        (
            "invites",
            "token_hash",
            invite["_id"],
            sha(a.invite_token),
            {"$set": {"status": "revoked"}},
        ),
    ]


async def test_secret_fields_are_hidden_from_every_read_path(world: World) -> None:
    org = world.mongo.org(world.a.org)
    for name, path, row_id, value, change in await _secret_cases(world):
        coll = org.coll(name)  # type: ignore[arg-type]
        raw_row = await world.raw[name].find_one({"_id": row_id})
        assert dig(raw_row, path) == value  # control: the secret really is in the row

        one = await coll.find_one({"_id": row_id})
        many = await coll.find({}, limit=50)
        claimed = await coll.find_one_and_update({"_id": row_id}, change)
        assert one is not None and claimed is not None and many
        for doc in (one, claimed, *many):
            assert dig(doc, path) is MISSING, (name, doc)
            assert str(value) not in repr(doc)

        for revealed in (
            await coll.find_one({"_id": row_id}, reveal=[path]),
            (await coll.find({"_id": row_id}, limit=1, reveal=[path]))[0],
            await coll.find_one_and_update({"_id": row_id}, change, reveal=[path]),
        ):
            assert revealed is not None
            assert dig(revealed, path) == value

        only = await coll.find_one({"_id": row_id}, projection={path: 1}, reveal=[path])
        assert only is not None and dig(only, path) == value
        with pytest.raises(TenancyViolation):
            await coll.find_one({"_id": row_id}, projection={path: 1})
        with pytest.raises(TenancyViolation):  # revealing something that is not a secret
            await coll.find_one({"_id": row_id}, reveal=["_id"])


async def test_a_secret_can_be_looked_up_by_exact_value_but_not_probed(world: World) -> None:
    a, b = world.a, world.b
    sessions = world.mongo.org(a.org).coll("sessions")
    digest = sha(session_token(a.session_ids[0]))

    hit = await sessions.find_one({"session_token_hash": digest})
    assert hit is not None and hit["_id"] == a.session_ids[0]
    assert "session_token_hash" not in hit
    assert await sessions.find_one({"session_token_hash": "0" * 64}) is None  # a miss is just None
    # the other tenant's digest does not resolve through our scope
    assert (
        await sessions.find_one({"session_token_hash": sha(session_token(b.session_ids[0]))})
        is None
    )

    for probe in ({"$gt": "0"}, {"$ne": digest}, {"$in": [digest]}, {"$exists": True}, "", None):
        with pytest.raises(TenancyViolation):
            await sessions.find_one({"session_token_hash": probe})
        with pytest.raises(TenancyViolation):
            await sessions.count({"session_token_hash": probe})
    with pytest.raises(TenancyViolation):
        await sessions.find_one({}, sort=[("session_token_hash", 1)])
    with pytest.raises(TenancyViolation):
        await sessions.find({}, limit=5, sort=[("session_token_hash", -1)])
    with pytest.raises(TenancyViolation):
        await sessions.update_one(
            {"_id": a.session_ids[0]}, {"$set": {"session_token_hash": digest}}
        )


# --- inserts ------------------------------------------------------------------------------------


async def test_an_org_view_stamps_org_id_and_refuses_tenant_fields(world: World) -> None:
    a, b = world.a, world.b
    memberships = world.mongo.org(a.org).coll("memberships")
    doc = {"_id": "mem_new", "user_id": "usr_new", "role": "member", "created_at": NOW}

    await memberships.insert_one(doc)
    stored = await world.raw["memberships"].find_one({"_id": "mem_new"})
    assert stored["org_id"] == a.org_id and "project_id" not in stored

    for naming in (
        {"org_id": a.org_id},
        {"org_id": b.org_id},
        {"project_id": a.project_id},  # an org view may not file a row under a project
        {"project_id": b.project_id},
    ):
        with pytest.raises(TenancyViolation):
            await memberships.insert_one({**doc, "_id": "mem_bad", **naming})
    for broken in ({"user_id": "x"}, {**doc, "_id": 5}, {**doc, "_id": ""}):
        with pytest.raises(TenancyViolation):
            await memberships.insert_one(broken)
    assert await world.raw["memberships"].find_one({"_id": "mem_bad"}) is None


async def test_only_a_project_view_can_create_project_rows(world: World) -> None:
    a = world.a
    sid = "ses_new"
    row = {
        "_id": sid,
        "prefix": f"{a.org_id}/{a.project_id}/{sid}",
        "session_token_hash": sha("x"),
        "status": "active",
        "started_at": NOW,
        "deadline_at": NOW + timedelta(seconds=180),
    }
    with pytest.raises(TenancyViolation):
        await world.mongo.org(a.org).coll("sessions").insert_one(row)
    assert await world.raw["sessions"].find_one({"_id": sid}) is None

    sessions = world.mongo.project(a.project).coll("sessions")
    await sessions.insert_one(row)
    stored = await world.raw["sessions"].find_one({"_id": sid})
    assert (stored["org_id"], stored["project_id"]) == (a.org_id, a.project_id)

    for naming in (
        {"org_id": a.org_id},
        {"project_id": a.project_id},
        {"project_id": a.project2_id},
    ):
        with pytest.raises(TenancyViolation):
            await sessions.insert_one({**row, "_id": "ses_new2", **naming})

    # a prefix that does not belong to this project is rejected by the server's own validator
    with pytest.raises(SchemaViolation):
        await sessions.insert_one(
            {**row, "_id": "ses_new3", "prefix": f"{a.org_id}/other/ses_new3"}
        )
    with pytest.raises(TenancyViolation):
        world.mongo.project(a.project).coll("memberships")  # type: ignore[arg-type]


# --- updates and deletes ------------------------------------------------------------------------


async def test_updates_cannot_change_tenancy_immutable_or_system_fields(world: World) -> None:
    a, b = world.a, world.b
    org, p1 = world.mongo.org(a.org), world.mongo.project(a.project)
    sid = a.session_ids[0]
    # (view, collection, filter, update, why it is refused). The view's own row is addressed by an
    # empty filter: its scope already is `_id`, so naming one is refused (checked further down).
    attempts: list[tuple[Any, str, Doc, Any, str]] = [
        (p1, "sessions", {"_id": sid}, {"$set": {"org_id": b.org_id}}, "may not touch 'org_id'"),
        (
            p1,
            "sessions",
            {"_id": sid},
            {"$set": {"project_id": a.project2_id}},
            "may not touch 'project_id'",
        ),
        (p1, "sessions", {"_id": sid}, {"$set": {"_id": "other"}}, "may not touch '_id'"),
        (p1, "sessions", {"_id": sid}, {"$unset": {"org_id": ""}}, "may not touch 'org_id'"),
        (p1, "sessions", {"_id": sid}, {"$set": {"prefix": "x/y/z"}}, "'prefix' is immutable"),
        (
            p1,
            "sessions",
            {"_id": sid},
            {"$set": {"session_token_hash": sha("new")}},
            "'session_token_hash' is immutable",
        ),
        (p1, "sessions", {"_id": sid}, {"$set": {"started_at": NOW}}, "'started_at' is immutable"),
        (org, "orgs", {}, {"$set": {"status": "active"}}, "'status' is immutable"),
        (org, "orgs", {}, {"$set": {"deleting_at": NOW}}, "'deleting_at' is immutable"),
        (org, "orgs", {}, {"$set": {"created_at": NOW}}, "'created_at' is immutable"),
        (org, "memberships", {}, {"$set": {"user_id": "usr_other"}}, "'user_id' is immutable"),
        (
            org,
            "projects",
            {"_id": a.project_id},
            {"$set": {"created_at": NOW}},
            "'created_at' is immutable",
        ),
        (
            org,
            "projects",
            {"_id": a.project_id},
            {"$rename": {"name": "org_id"}},
            r"'\$rename' is not allowed",
        ),
        (
            org,
            "projects",
            {"_id": a.project_id},
            [{"$set": {"org_id": b.org_id}}],
            "pipeline updates are not allowed",
        ),
    ]
    before = await snapshot(world.raw, a.org_id)
    for view, name, filter_, update, why in attempts:
        coll = view.coll(name)
        with pytest.raises(TenancyViolation, match=why):
            await coll.update_one(filter_, update)
        with pytest.raises(TenancyViolation, match=why):
            await coll.update_many(filter_, update)
        with pytest.raises(TenancyViolation, match=why):
            await coll.find_one_and_update(filter_, update)
    assert await snapshot(world.raw, a.org_id) == before

    # controls: the mutable fields next to them can still change, through the same filter shapes
    done = {"$set": {"status": "ended", "ended_at": NOW, "ticket_status": "pending"}}
    assert (await p1.coll("sessions").update_one({"_id": sid}, done)).modified == 1
    rename = {"$set": {"name": "Alpha Inc"}}
    assert (await org.coll("orgs").update_one({}, rename)).modified == 1
    assert (await org.coll("memberships").update_one({}, {"$set": {"role": "admin"}})).modified == 1
    assert (await org.coll("projects").update_one({"_id": a.project_id}, rename)).modified == 1

    # the org's own row has no `_id` to pass: the scope supplies it
    with pytest.raises(TenancyViolation, match="names scope field '_id'"):
        await org.coll("orgs").update_one({"_id": a.org_id}, rename)
    with pytest.raises(TenancyViolation, match="names scope field '_id'"):
        await org.coll("orgs").find_one({"_id": b.org_id})
    assert (await org.coll("orgs").find_one({})) is not None


async def test_writes_never_touch_another_tenants_rows(world: World) -> None:
    a, b = world.a, world.b
    org = world.mongo.org(a.org)
    before = await snapshot(world.raw, b.org_id)
    owned = {
        n: await world.raw[n].count_documents({"org_id": a.org_id}) for n in TENANT_COLLECTIONS
    }

    edits: dict[str, Doc] = {
        "projects": {"$set": {"name": "hacked"}},
        "project_keys": {"$set": {"label": "hacked"}},
        "sessions": {"$set": {"status": "abandoned"}},
        "memberships": {"$set": {"role": "viewer"}},
        "invites": {"$set": {"status": "revoked"}},
        "usage_counters": {"$inc": {"count": 5}},
    }
    for name, edit in edits.items():
        coll = org.coll(name)  # type: ignore[arg-type]
        assert (await coll.update_many({}, edit)).matched == owned[name], name
        assert (await coll.update_one({}, edit)).matched == 1, name
        assert await coll.find_one_and_update({}, edit) is not None, name
        assert await coll.delete_many({"_id": {"$in": [*b.session_ids, b.project_id]}}) == 0, name
        assert await coll.delete_many({}) == owned[name], name
        assert await coll.count({}) == 0, name  # control: the operations really ran for alpha
    with pytest.raises(TenancyViolation):
        await org.coll("audit_events").delete_many({})

    assert await snapshot(world.raw, b.org_id) == before


async def test_an_upsert_onto_another_tenants_id_fails_closed(world: World) -> None:
    a, b = world.a, world.b
    projects = world.mongo.org(a.org).coll("projects")
    row = {
        "$set": {
            "name": "mine now",
            "slug": "mine-now",
            "status": "active",
            "allowed_origins": [],
            "review_required": False,
        },
        "$setOnInsert": {"created_at": NOW},
    }
    before = await snapshot(world.raw, b.org_id)

    with pytest.raises(DuplicateKey):
        await projects.update_one({"_id": b.project_id}, row, upsert=True)
    with pytest.raises(DuplicateKey):
        await projects.find_one_and_update({"_id": b.project_id}, row, upsert=True)
    assert await snapshot(world.raw, b.org_id) == before

    created = await projects.update_one({"_id": "prj_alpha_3"}, row, upsert=True)  # control
    assert created.upserted_id == "prj_alpha_3"
    stored = await world.raw["projects"].find_one({"_id": "prj_alpha_3"})
    assert stored["org_id"] == a.org_id and stored["created_at"] == NOW


async def test_the_rules_for_upserts(world: World) -> None:
    a = world.a
    org = world.mongo.org(a.org)
    projects = org.coll("projects")
    name = {"$set": {"name": "x"}}

    for filter_ in ({"name": "x"}, {}, {"_id": {"$ne": "x"}}, {"_id": ""}, {"_id": 5}):
        with pytest.raises(TenancyViolation, match="string _id equality"):
            await projects.update_one(filter_, name, upsert=True)
    # an org view may not create project rows or its own org row
    with pytest.raises(TenancyViolation, match="may not create sessions rows"):
        await org.coll("sessions").update_one({"_id": "ses_x"}, name, upsert=True)
    with pytest.raises(TenancyViolation, match="may not create orgs rows"):
        await org.coll("orgs").update_one({}, name, upsert=True)
    with pytest.raises(TenancyViolation, match="may not create sessions rows"):
        await org.coll("sessions").find_one_and_update({"_id": "ses_x"}, name, upsert=True)
    assert await world.raw["sessions"].find_one({"_id": "ses_x"}) is None

    # immutable fields can be written once, through $setOnInsert on an upsert, and never after
    memberships = org.coll("memberships")
    insert = {"$setOnInsert": {"user_id": "usr_up", "created_at": NOW}, "$set": {"role": "viewer"}}
    first = await memberships.update_one({"_id": "mem_up"}, insert, upsert=True)
    assert first.upserted_id == "mem_up"
    again = await memberships.update_one({"_id": "mem_up"}, insert, upsert=True)
    assert again.upserted_id is None and again.matched == 1
    stored = await world.raw["memberships"].find_one({"_id": "mem_up"})
    assert (stored["org_id"], stored["user_id"], stored["role"]) == (a.org_id, "usr_up", "viewer")
    with pytest.raises(TenancyViolation):
        await memberships.update_one({"_id": "mem_up"}, {"$set": {"user_id": "usr_x"}}, upsert=True)
    with pytest.raises(TenancyViolation):
        await memberships.update_one(
            {"_id": "mem_up"}, {"$setOnInsert": {"org_id": world.b.org_id}}, upsert=True
        )


async def test_concurrent_upserts_of_one_counter_lose_no_increment(world: World) -> None:
    a = world.a
    counters = world.mongo.project(a.project).coll("usage_counters")
    counter_id = usage_id(a.project_id, "session_hour", "2026102513", "")
    first_use = {
        "kind": "session_hour",
        "bucket": "2026102513",
        "subject": "",
        "expires_at": NOW + timedelta(hours=2),
    }

    async def bump() -> WriteResult:
        return await counters.update_one(
            {"_id": counter_id}, {"$inc": {"count": 1}, "$setOnInsert": first_use}, upsert=True
        )

    results = await asyncio.gather(*(bump() for _ in range(25)))
    stored = await world.raw["usage_counters"].find_one({"_id": counter_id})
    assert stored["count"] == 25
    assert (stored["org_id"], stored["project_id"]) == (a.org_id, a.project_id)
    assert [r.upserted_id for r in results].count(counter_id) == 1

    # a counter id that belongs to another project is refused by the server's validator
    with pytest.raises((SchemaViolation, DuplicateKey)):
        await counters.update_one(
            {"_id": usage_id(world.b.project_id, "session_hour", "2026102513", "")},
            {"$inc": {"count": 1}, "$setOnInsert": first_use},
            upsert=True,
        )


async def test_audit_events_are_append_only(world: World) -> None:
    a = world.a
    audit = world.mongo.org(a.org).coll("audit_events")
    event = {
        "_id": "aud_new",
        "actor": {"type": "user", "id": a.user_id},
        "action": "x.y",
        "at": NOW,
    }

    await audit.insert_one(event)
    stored = await world.raw["audit_events"].find_one({"_id": "aud_new"})
    assert stored["org_id"] == a.org_id and "project_id" not in stored
    await world.mongo.project(a.project).coll("audit_events").insert_one({**event, "_id": "aud_p"})
    assert (await world.raw["audit_events"].find_one({"_id": "aud_p"}))[
        "project_id"
    ] == a.project_id

    before = await snapshot(world.raw, a.org_id)
    change = {"$set": {"action": "x.z"}}
    for call in (
        audit.update_one({"_id": "aud_new"}, change),
        audit.update_one({"_id": "aud_new"}, change, upsert=True),
        audit.update_many({}, change),
        audit.find_one_and_update({"_id": "aud_new"}, change),
        audit.delete_one({"_id": "aud_new"}),
        audit.delete_many({}),
    ):
        with pytest.raises(TenancyViolation):
            await call
    assert await snapshot(world.raw, a.org_id) == before


async def test_a_job_claim_hands_each_row_to_exactly_one_caller(world: World) -> None:
    a, b = world.a, world.b
    await world.raw["sessions"].insert_many(
        session_doc(
            a.org_id,
            a.project_id,
            f"ses_alpha_q{i}",
            status="ended",
            ended_at=NOW + timedelta(seconds=i),
            ticket_status="pending",
        )
        for i in range(8)
    )
    pending = await world.raw["sessions"].count_documents(
        {"org_id": a.org_id, "ticket_status": "pending"}
    )
    sessions = world.mongo.org(a.org).coll("sessions")

    async def claim() -> Doc | None:
        return await sessions.find_one_and_update(
            {"ticket_status": "pending"},
            {"$set": {"ticket_status": "creating"}},
            sort=[("ended_at", 1)],
        )

    claimed = await asyncio.gather(*(claim() for _ in range(pending + 3)))
    won = [doc for doc in claimed if doc is not None]
    assert len(won) == pending == 10
    assert len({doc["_id"] for doc in won}) == pending  # nobody got the same row twice
    assert all(doc["ticket_status"] == "creating" for doc in won)
    assert claimed.count(None) == 3
    still = await world.raw["sessions"].count_documents(
        {"org_id": b.org_id, "ticket_status": "pending"}
    )
    assert still == 2  # bravo's pending rows were never offered to alpha's claim

    before = await sessions.find_one_and_update(
        {"_id": a.session_ids[1]}, {"$set": {"ticket_status": "failed"}}, after=False
    )
    assert before is not None and before["ticket_status"] == "creating"


async def test_deletes_are_scoped(world: World) -> None:
    a, b = world.a, world.b
    sessions = world.mongo.org(a.org).coll("sessions")
    assert await sessions.delete_one({"_id": b.session_ids[0]}) == 0
    assert await sessions.delete_one({"_id": a.session_ids[0]}) == 1  # control
    assert await sessions.delete_many({}) == 3
    assert await world.raw["sessions"].count_documents({"org_id": b.org_id}) == 4
    assert await world.raw["sessions"].count_documents({"org_id": a.org_id}) == 0


async def test_database_errors_become_the_data_layers_own_and_carry_no_row_contents(
    world: World,
) -> None:
    a, b = world.a, world.b
    keys = world.mongo.project(a.project).coll("project_keys")
    clash = {"_id": "key_clash", "public_key": b.public_key, "status": "active", "created_at": NOW}

    with pytest.raises(DuplicateKey) as dup:
        await keys.insert_one(clash)
    assert dup.value.collection == "project_keys" and dup.value.index == "public_key_unique"
    assert b.public_key not in str(dup.value)  # the value belongs to another tenant
    assert dup.value.__suppress_context__ is True and dup.value.__cause__ is None

    bad = {"_id": "mem_bad_role", "user_id": "usr_x", "role": "emperor", "created_at": NOW}
    with pytest.raises(SchemaViolation) as invalid:
        await world.mongo.org(a.org).coll("memberships").insert_one(bad)
    assert "emperor" not in str(invalid.value)
    assert invalid.value.__suppress_context__ is True


# --- the organisation's lifecycle ---------------------------------------------------------------


async def test_mark_deleting_happens_once_and_never_for_a_suspended_org(world: World) -> None:
    a, b = world.a, world.b
    a_org, b_org = world.mongo.org(a.org), world.mongo.org(b.org)
    stamp = NOW + timedelta(minutes=5)

    assert await a_org.mark_deleting(now=stamp) is True
    stored = await world.raw["orgs"].find_one({"_id": a.org_id})
    assert (stored["status"], stored["deleting_at"], stored["updated_at"]) == (
        "deleting",
        stamp,
        stamp,
    )
    assert await a_org.mark_deleting() is False
    assert (await world.raw["orgs"].find_one({"_id": b.org_id}))["status"] == "active"

    # a suspension is the operator's decision; the tenant cannot turn it into a deletion
    await world.raw["orgs"].update_one({"_id": b.org_id}, {"$set": {"status": "suspended"}})
    assert await b_org.mark_deleting() is False
    assert (await world.raw["orgs"].find_one({"_id": b.org_id}))["status"] == "suspended"


async def test_two_admins_pressing_delete_at_once_start_one_deletion(world: World) -> None:
    org = world.mongo.org(world.a.org)
    results = await asyncio.gather(*(org.mark_deleting() for _ in range(10)))
    assert results.count(True) == 1 and results.count(False) == 9


async def test_a_purge_needs_the_deleting_mark_and_removes_everything_the_org_owns(
    world: World,
) -> None:
    a, b = world.a, world.b
    a_org, b_org = world.mongo.org(a.org), world.mongo.org(b.org)
    bravo_before = await b_org.count_all()
    alpha_before = await a_org.count_all()
    assert alpha_before == {
        "usage_counters": 1,
        "usage_events": 0,
        "usage_periods": 0,
        "email_jobs": 0,
        "notification_prefs": 0,
        "comments": 0,
        "jobs": 0,
        "idempotency_keys": 0,
        "api_tokens": 0,
        "deliveries": 0,
        "oauth_states": 0,
        "destinations": 0,
        "connections": 0,
        "sessions": 4,
        "project_keys": 2,
        "invites": 1,
        "saved_views": 0,
        "memberships": 1,
        "audit_events": 2,
        "projects": 2,
        "orgs": 1,
    }

    with pytest.raises(TenancyViolation):  # active
        await a_org.purge_all()
    await world.raw["orgs"].update_one({"_id": a.org_id}, {"$set": {"status": "suspended"}})
    with pytest.raises(TenancyViolation):  # suspended
        await a_org.purge_all()
    await world.raw["orgs"].update_one({"_id": a.org_id}, {"$set": {"status": "active"}})
    assert await a_org.count_all() == alpha_before  # the refused purges deleted nothing

    assert await a_org.mark_deleting() is True
    assert await a_org.purge_all() == alpha_before
    assert set((await a_org.count_all()).values()) == {0}
    assert await b_org.count_all() == bravo_before

    # a user is a global identity row, not a tenant row: purging an org leaves it (docs/tenancy.md)
    assert await world.raw["users"].count_documents({"_id": a.user_id}) == 1
    # safe to run again, e.g. after a crash half way through
    assert set((await a_org.purge_all()).values()) == {0}


# --- identity rows ------------------------------------------------------------------------------


async def test_identity_rows_are_reachable_only_by_key(world: World) -> None:
    a = world.a
    users = world.mongo.identity().coll("users")
    email = a.email.lower()

    found = await users.find_one({"_id": a.user_id})
    assert found is not None and found["email"] == a.email
    by_email = await users.find_one({"email_lc": email})
    assert by_email is not None and by_email["_id"] == a.user_id
    assert await users.find_one({"email_lc": "nobody@nowhere.example"}) is None
    assert [u["_id"] for u in await users.find({"email_lc": email}, limit=5)] == [a.user_id]

    for filter_ in (
        {},
        {"status": "active"},
        {"_id": {"$ne": None}},
        {"_id": {"$gt": ""}},
        {"_id": {"$in": [a.user_id]}},
        {"email_lc": {"$regex": ".*"}},
        {"$or": [{"_id": a.user_id}]},
        {"_id": ""},
        {"_id": None},
        {"email_lc": 5},
    ):
        with pytest.raises(TenancyViolation):
            await users.find_one(filter_)
        with pytest.raises(TenancyViolation):
            await users.find(filter_, limit=5)

    tokens = world.mongo.identity().coll("auth_tokens")
    assert len(await tokens.find({"user_id": a.user_id}, limit=10)) == 1
    assert await tokens.find_one({"_id": sha(a.token)}) is not None
    with pytest.raises(TenancyViolation):
        await tokens.find({"kind": "dashboard"}, limit=10)


async def test_a_password_hash_is_hidden_and_cannot_be_probed(world: World) -> None:
    a = world.a
    users = world.mongo.identity().coll("users")
    plain = await users.find_one({"_id": a.user_id})
    assert plain is not None and "password_hash" not in plain
    assert "password_hash" not in (await users.find({"_id": a.user_id}, limit=1))[0]
    stored = (await world.raw["users"].find_one({"_id": a.user_id}))["password_hash"]
    assert stored.startswith("scrypt$") and stored != VALID_SCRYPT  # a real hash, not a stand-in
    revealed = await users.find_one({"_id": a.user_id}, reveal=["password_hash"])
    assert revealed is not None and revealed["password_hash"] == stored

    exact = {"_id": a.user_id, "password_hash": stored}
    assert await users.find_one(exact) is not None
    assert await users.find_one({"_id": a.user_id, "password_hash": "scrypt$nope"}) is None
    for probe in ({"$gt": ""}, {"$ne": "x"}, {"$exists": True}, ""):
        with pytest.raises(TenancyViolation):
            await users.find_one({"_id": a.user_id, "password_hash": probe})
    with pytest.raises(TenancyViolation):
        await users.find_one({"_id": a.user_id}, projection={"password_hash": 1})


async def test_identity_writes_are_keyed_and_cannot_touch_protected_fields(world: World) -> None:
    a, b = world.a, world.b
    identity = world.mongo.identity()
    users, tokens = identity.coll("users"), identity.coll("auth_tokens")

    renamed = await users.update_one({"_id": a.user_id}, {"$set": {"name": "Alpha Owner"}})
    assert renamed.modified == 1
    assert (await users.update_one({"_id": "usr_missing"}, {"$set": {"name": "x"}})).matched == 0
    with pytest.raises(TenancyViolation):
        await users.update_one({"status": "active"}, {"$set": {"name": "x"}})
    for update in (
        {"$set": {"created_at": NOW}},
        {"$set": {"_id": "usr_x"}},
        {"$set": {"org_id": a.org_id}},
        {"$rename": {"name": "email"}},
    ):
        with pytest.raises(TenancyViolation):
            await users.update_one({"_id": a.user_id}, update)

    with pytest.raises(DuplicateKey) as dup:
        await users.insert_one(user_doc("usr_dup", a.email.upper()))
    assert dup.value.index == "email_lc_unique"
    with pytest.raises(TenancyViolation):
        await users.insert_one({**user_doc("usr_new", "new@x.example"), "org_id": a.org_id})

    # "log out everywhere" removes one user's tokens and nobody else's
    await world.raw["auth_tokens"].insert_one(auth_token_doc("second-device", a.user_id))
    assert await tokens.delete_many({"user_id": a.user_id}) == 2
    assert await world.raw["auth_tokens"].count_documents({"user_id": b.user_id}) == 1
    for filter_ in ({}, {"kind": "dashboard"}, {"user_id": {"$ne": "x"}}, {"user_id": ""}):
        with pytest.raises(TenancyViolation):
            await tokens.delete_many(filter_)
    assert await world.raw["auth_tokens"].count_documents({"user_id": b.user_id}) == 1


# --- which view can reach which collection ------------------------------------------------------

ORG_REACHABLE = ("orgs", *TENANT_COLLECTIONS)
PROJECT_REACHABLE = ("project_keys", "sessions", "usage_counters", "audit_events")


async def test_views_refuse_collections_outside_their_reach(world: World) -> None:
    org = world.mongo.org(world.a.org)
    project = world.mongo.project(world.a.project)
    identity = world.mongo.identity()

    for name in ORG_REACHABLE:
        org.coll(name)  # type: ignore[arg-type]
    for name in PROJECT_REACHABLE:
        project.coll(name)  # type: ignore[arg-type]
    for name in ("users", "auth_tokens"):
        identity.coll(name)  # type: ignore[arg-type]

    for name in ("users", "auth_tokens", "schema_migrations", "nope", "system.profile", ""):
        with pytest.raises(TenancyViolation):
            org.coll(name)  # type: ignore[arg-type]
    for name in (
        "orgs",
        "memberships",
        "projects",
        "invites",
        "users",
        "schema_migrations",
        "nope",
    ):
        with pytest.raises(TenancyViolation):
            project.coll(name)  # type: ignore[arg-type]
    for name in (*ORG_REACHABLE, "schema_migrations", "nope"):
        with pytest.raises(TenancyViolation):
            identity.coll(name)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad_id",
    ["", "a/b", "a.b", "../x", "x" * 65, "x y", "$ne", "-lead", "org\n", "é", 5, None, {"$ne": 1}],
    ids=repr,
)
async def test_scope_ids_are_validated_before_a_view_exists(world: World, bad_id: Any) -> None:
    a = world.a
    with pytest.raises(TenancyViolation):
        world.mongo.org(FakeOrg(bad_id))
    with pytest.raises(TenancyViolation):
        world.mongo.project(FakeProject(a.org_id, bad_id))
    with pytest.raises(TenancyViolation):
        world.mongo.project(FakeProject(bad_id, a.project_id))
    world.mongo.org(FakeOrg("x" * 64))  # control: the longest valid id is fine


# --- every command names its scope, and joins the transaction it was made in --------------------


async def exercise_project(project: Any, a: Tenant) -> None:
    """Calls through a ProjectDb."""
    counter = usage_id(a.project_id, "session_hour", "2026102513", "")
    first_use = {
        "kind": "session_hour",
        "bucket": "2026102513",
        "subject": "",
        "expires_at": NOW + timedelta(hours=2),
    }
    await project.coll("sessions").find({}, limit=5)
    await project.coll("sessions").find_one({"_id": a.session_ids[0]})
    await project.coll("sessions").update_many({}, {"$set": {"status": "ended"}})
    await project.coll("usage_counters").update_one(
        {"_id": counter}, {"$inc": {"count": 1}, "$setOnInsert": first_use}, upsert=True
    )
    await project.coll("audit_events").insert_one(
        {"_id": "aud_ops", "actor": {"type": "system", "id": "x"}, "action": "x.y", "at": NOW}
    )


async def exercise_identity(identity: Any, a: Tenant) -> None:
    """Calls through an IdentityDb: every method of both identity collections."""
    users, tokens = identity.coll("users"), identity.coll("auth_tokens")
    await users.find_one({"_id": a.user_id})
    await users.find({"_id": a.user_id}, limit=1)
    await users.insert_one(user_doc("usr_ops", "ops@example.com"))
    await users.update_one({"_id": "usr_ops"}, {"$set": {"name": "Ops"}})
    await tokens.delete_one({"_id": sha(a.token)})
    await tokens.delete_many({"user_id": a.user_id})


async def exercise_org(org: Any, a: Tenant) -> None:
    """Calls through an OrgDb: every method of a scoped collection, then the org's lifecycle."""
    sessions, projects, memberships = (org.coll(n) for n in ("sessions", "projects", "memberships"))
    await sessions.find({}, limit=5)
    await sessions.find_one({"_id": a.session_ids[0]})
    await sessions.count({})
    await sessions.count({}, limit=2)
    await sessions.aggregate([{"$count": "n"}])
    await projects.update_one({"_id": a.project_id}, {"$set": {"name": "p1"}})
    await projects.update_many({}, {"$set": {"review_required": True}})
    await projects.find_one_and_update({"_id": a.project_id}, {"$set": {"name": "p2"}})
    await memberships.insert_one(
        {"_id": "mem_ops", "user_id": "usr_ops", "role": "viewer", "created_at": NOW}
    )
    await memberships.delete_one({"_id": "mem_ops"})
    await org.coll("invites").delete_many({})
    await org.coll("orgs").update_one({}, {"$set": {"name": "Alpha 2"}})
    await org.count_all()
    assert await org.mark_deleting()
    await org.purge_all()  # last: it removes the org


async def exercise_every_operation(src: Any, a: Tenant) -> None:
    """One call of every method on every view. `src` is a Mongo or a transaction."""
    await exercise_project(src.project(a.project), a)
    await exercise_identity(src.identity(), a)
    await exercise_org(src.org(a.org), a)


async def test_every_command_carries_the_tag_of_its_own_scope(
    world: World, spy: CommandSpy
) -> None:
    a = world.a
    name = world.mongo.db_name
    phases = [
        (exercise_project, world.mongo.project(a.project), f"t={a.org_id}/{a.project_id}"),
        (exercise_identity, world.mongo.identity(), "idn"),
        (exercise_org, world.mongo.org(a.org), f"t={a.org_id}"),
    ]
    for exercise, view, tag in phases:
        spy.reset()
        await exercise(view, a)
        events = [e for e in spy.on(name) if e.command != "getMore"]
        assert len(events) >= 5, "the spy saw too little: the check below would be vacuous"
        assert spy.untagged(name) == []
        # Exactly this scope's tag: not another tenant's, not a broader scope's, not none.
        assert {event.comment for event in events} == {tag}, exercise.__name__


class Abort(Exception):
    pass


async def everything(raw: Any, *collections: str) -> dict[str, list[Doc]]:
    return {
        name: sorted(await raw[name].find({}).to_list(None), key=lambda row: row["_id"])
        for name in collections
    }


async def test_every_operation_joins_its_transaction_and_rolls_back_with_it(
    world: World, spy: CommandSpy
) -> None:
    a, b = world.a, world.b
    name = world.mongo.db_name
    all_collections = ("orgs", "users", "auth_tokens", *TENANT_COLLECTIONS)
    before = await everything(world.raw, *all_collections)
    bravo = await snapshot(world.raw, b.org_id)

    async def inside(tx: Any) -> None:
        await exercise_every_operation(tx, a)
        raise Abort

    spy.reset()
    with pytest.raises(Abort):
        await world.mongo.transaction(inside)

    commands = [e for e in spy.on(name) if e.command != "getMore"]
    assert len(commands) >= 30, "the spy saw too little: the check below would be vacuous"
    outside = [e for e in commands if not e.in_transaction]
    assert outside == [], "these commands ran outside the transaction their view was made in"
    assert await everything(world.raw, *all_collections) == before  # nothing was committed

    # The control: the same calls, outside a transaction, do change the data. Only alpha's: bravo
    # shares every collection with it and must come out exactly as it went in, both times.
    await exercise_every_operation(world.mongo, a)
    after = await everything(world.raw, *all_collections)
    assert all(after[c] != before[c] for c in ("orgs", "users", "auth_tokens", "sessions"))
    assert await snapshot(world.raw, b.org_id) == bravo


async def test_every_read_has_a_server_side_time_limit(world: World, spy: CommandSpy) -> None:
    """One tenant's pathological query must not hold a connection: the server cuts it off."""
    a = world.a
    org, p1, identity = (
        world.mongo.org(a.org),
        world.mongo.project(a.project),
        world.mongo.identity(),
    )
    spy.reset()

    await org.coll("sessions").find({}, limit=5)  # find
    await org.coll("projects").find_one({"_id": a.project_id})  # find
    await org.coll("sessions").count({})  # aggregate
    await org.coll("sessions").count({}, limit=2)  # aggregate
    await org.coll("sessions").aggregate([{"$count": "n"}])  # aggregate
    await org.coll("projects").find_one_and_update({"_id": a.project_id}, {"$set": {"name": "p"}})
    await p1.coll("sessions").find_one_and_update(
        {"_id": a.session_ids[0]}, {"$set": {"status": "ended"}}
    )  # two findAndModify
    await identity.coll("users").find_one({"_id": a.user_id})  # find
    await identity.coll("users").find({"_id": a.user_id}, limit=1)  # find
    await org.count_all()  # one aggregate per collection the org owns, and one for its own row
    assert await org.mark_deleting()
    await org.purge_all()  # one find, then deletes

    events = spy.on(world.mongo.db_name)
    reads = [e for e in events if e.command in {"find", "aggregate", "findAndModify"}]
    expected = 10 + len(_ORG_ORDER) + 1  # the ten reads above, then count_all's
    assert len(reads) == expected, "the spy must see every read, or the check below proves nothing"
    assert {e.max_time_ms for e in reads} == {MAX_TIME_MS}
    # The control: the spy does tell a limited command from an unlimited one. MongoDB offers no
    # server-side limit for writes, so none is sent (docs/tenancy.md lists this as a known gap).
    writes = [e for e in events if e.command in {"update", "delete"}]
    assert writes
    assert {e.max_time_ms for e in writes} == {None}
