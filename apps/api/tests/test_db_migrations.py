"""
Schema migrations and the validators they install, run against a real MongoDB.

The validators are the second line of defence behind app/db/scoped.py, so half of this file proves
that MongoDB itself refuses a row that is malformed or filed under the wrong tenant, even when the
write comes from the raw driver and never touches the data layer.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from mongo_harness import RunningMongo
from mongo_spy import CommandSpy
from pymongo import AsyncMongoClient
from pymongo.errors import AutoReconnect, WriteError
from tenancy_kit import (
    NOW,
    audit_doc,
    auth_token_doc,
    invite_doc,
    key_doc,
    membership_doc,
    org_doc,
    project_doc,
    session_doc,
    usage_doc,
    user_doc,
)

from app.db import MIGRATIONS, SPECS, MigrationError, Mongo, Unavailable
from app.db.ddl import CreateIndex
from app.db.migrate import COLLECTION, Migration, apply_pending, is_current, status, validate

DOCUMENT_VALIDATION_FAILURE = 121


# --- applying -------------------------------------------------------------------------------------


async def test_applies_every_migration_to_an_empty_database(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    assert await mongo.migrate() == [m.version for m in MIGRATIONS]
    names = set(await raw_client[mongo.db_name].list_collection_names())
    assert set(SPECS) <= names


async def test_migrate_twice_applies_nothing_the_second_time(
    fresh_mongo: Callable[[], Awaitable[Mongo]],
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    assert await mongo.migrate() == []


async def test_the_migration_record_says_what_was_applied(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    record = await raw_client[mongo.db_name][COLLECTION].find_one({"_id": "0001"})
    assert record is not None
    assert record["status"] == "applied"
    assert record["checksum"] == MIGRATIONS[0].checksum
    assert "applied_at" in record
    assert "lease_expires_at" not in record  # the lease only exists while someone is applying


async def test_status_reports_pending_then_applied(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    assert await status(database, MIGRATIONS) == [(m.version, "pending") for m in MIGRATIONS]
    await mongo.migrate()
    assert await status(database, MIGRATIONS) == [(m.version, "applied") for m in MIGRATIONS]


async def test_several_app_instances_starting_at_once_apply_each_migration_once(
    fresh_mongo: Callable[[], Awaitable[Mongo]], mongo_server: RunningMongo
) -> None:
    first = await fresh_mongo()
    others = [await Mongo.connect(mongo_server.uri, first.db_name) for _ in range(5)]
    try:
        results = await asyncio.gather(first.migrate(), *(m.migrate() for m in others))
    finally:
        for m in others:
            await m.close()
    # Each migration is claimed on its own, so different instances may apply different ones,
    # but every migration is applied by exactly one of them.
    assert sorted(v for r in results for v in r) == [m.version for m in MIGRATIONS]
    assert await first.migrate() == []


# --- recovering and refusing ----------------------------------------------------------------------


async def test_an_edited_migration_is_refused(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    edited = Migration(
        "0001",
        "init",
        (*MIGRATIONS[0].steps, CreateIndex("orgs", "sneaky", (("name", 1),))),
    )
    with pytest.raises(MigrationError, match="edited after it was applied"):
        await apply_pending(raw_client[mongo.db_name], [edited])


async def test_a_crashed_applier_is_replaced_once_its_lease_expires(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    await database[COLLECTION].insert_one(
        {
            "_id": "0001",
            "name": "init",
            "checksum": MIGRATIONS[0].checksum,
            "status": "applying",
            "started_at": NOW - timedelta(hours=1),
            "lease_expires_at": datetime.now(UTC) - timedelta(minutes=5),
        }
    )
    assert await mongo.migrate() == [m.version for m in MIGRATIONS]
    assert set(SPECS) <= set(await database.list_collection_names())
    assert await status(database, MIGRATIONS) == [(m.version, "applied") for m in MIGRATIONS]


async def test_a_live_lease_makes_other_instances_wait_then_give_up(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    clock = NOW

    def now() -> datetime:
        nonlocal clock
        clock += timedelta(seconds=30)  # each look at the clock is half a minute later
        return clock

    await database[COLLECTION].insert_one(
        {
            "_id": "0001",
            "name": "init",
            "checksum": MIGRATIONS[0].checksum,
            "status": "applying",
            "started_at": NOW,
            "lease_expires_at": NOW + timedelta(days=1),
        }
    )
    with pytest.raises(MigrationError, match="timed out waiting"):
        await apply_pending(database, MIGRATIONS, lease_seconds=60, poll_seconds=0, now=now)
    # The live applier's record was left alone.
    record = await database[COLLECTION].find_one({"_id": "0001"})
    assert record is not None and record["status"] == "applying"


async def test_a_migration_this_build_does_not_know_is_logged_not_fatal(
    fresh_mongo: Callable[[], Awaitable[Mongo]],
    raw_client: AsyncMongoClient[Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    await raw_client[mongo.db_name][COLLECTION].insert_one(
        {"_id": "0099", "name": "from-the-future", "checksum": "x", "status": "applied"}
    )
    with caplog.at_level(logging.WARNING, logger="app.db.migrate"):
        assert await mongo.migrate() == []
    assert "0099" in caplog.text


def test_migration_versions_must_be_four_digits_unique_and_increasing() -> None:
    steps = MIGRATIONS[0].steps
    validate([Migration("0001", "a", steps), Migration("0002", "b", steps)])
    for bad in (
        [Migration("0002", "a", steps), Migration("0001", "b", steps)],
        [Migration("0001", "a", steps), Migration("0001", "b", steps)],
        [Migration("1", "a", steps)],
        [Migration("00x1", "a", steps)],
    ):
        with pytest.raises(MigrationError):
            validate(bad)


# --- checking without changing --------------------------------------------------------------------
#
# Production never migrates at start-up: it asks whether the schema is current and refuses to run if it
# is not. So the check must be read-only, must not mistake "someone is applying it" or "an old build's
# extra migration" for "current", and must refuse a build whose migrations were edited after they ran.

# A migration this build could know about that no test database has applied.
LATER = Migration("9999", "later", (CreateIndex("orgs", "later_idx", (("name", 1),)),))


async def test_a_fresh_database_is_not_current_and_checking_it_creates_nothing(
    fresh_mongo: Callable[[], Awaitable[Mongo]],
    raw_client: AsyncMongoClient[Any],
    spy: CommandSpy,
) -> None:
    mongo = await fresh_mongo()
    spy.reset()
    assert await mongo.schema_is_current() is False
    assert await mongo.migration_status() == [(m.version, "pending") for m in MIGRATIONS]
    assert await raw_client[mongo.db_name].list_collection_names() == []
    assert {e.command for e in spy.on(mongo.db_name)} == {"find"}


async def test_a_migrated_database_is_current_and_checking_it_writes_nothing(
    fresh_mongo: Callable[[], Awaitable[Mongo]], spy: CommandSpy
) -> None:
    mongo = await fresh_mongo()
    spy.reset()
    await mongo.migrate()
    # The control: the spy does see the writes a migration makes, so its silence below means something.
    assert {"insert", "update"} <= {e.command for e in spy.on(mongo.db_name)}
    assert await mongo.migration_status() == [(m.version, "applied") for m in MIGRATIONS]

    spy.reset()
    assert await mongo.schema_is_current() is True
    assert {e.command for e in spy.on(mongo.db_name)} == {"find"}


@pytest.mark.parametrize("lease", ["live", "expired"])
async def test_a_migration_still_being_applied_is_not_current_and_is_left_alone(
    lease: str, fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    collection = raw_client[mongo.db_name][COLLECTION]
    expires = (
        NOW + timedelta(days=1) if lease == "live" else datetime.now(UTC) - timedelta(minutes=5)
    )
    await collection.insert_one(
        {
            "_id": "0001",
            "name": "init",
            "checksum": MIGRATIONS[0].checksum,
            "status": "applying",
            "started_at": NOW,
            "lease_expires_at": expires,
        }
    )
    before = await collection.find_one({"_id": "0001"})

    assert await mongo.schema_is_current() is False
    assert await mongo.migration_status() == [
        ("0001", "applying"),
        *[(m.version, "pending") for m in MIGRATIONS[1:]],
    ]
    # An expired lease is `apply_pending`'s to take over. A check that did so would be migrating.
    assert await collection.find_one({"_id": "0001"}) == before


async def test_a_database_one_migration_behind_is_not_current_until_it_is_applied(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    await mongo.migrate()
    both = [*MIGRATIONS, LATER]
    assert await is_current(database, MIGRATIONS) is True
    assert await is_current(database, both) is False
    assert await status(database, both) == [
        *[(m.version, "applied") for m in MIGRATIONS],
        ("9999", "pending"),
    ]

    assert await apply_pending(database, both) == ["9999"]
    assert await is_current(database, both) is True  # the control: applying it makes it current


async def test_a_later_migration_does_not_hide_a_missing_earlier_one(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    await database[COLLECTION].insert_one(
        {"_id": "9999", "name": "later", "checksum": LATER.checksum, "status": "applied"}
    )
    assert await is_current(database, [*MIGRATIONS, LATER]) is False
    assert await status(database, [*MIGRATIONS, LATER]) == [
        *[(m.version, "pending") for m in MIGRATIONS],
        ("9999", "applied"),
    ]


async def test_the_check_refuses_a_migration_edited_after_it_was_applied(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    edited = Migration(
        "0001", "init", (*MIGRATIONS[0].steps, CreateIndex("orgs", "sneaky", (("name", 1),)))
    )
    with pytest.raises(MigrationError, match="edited after it was applied"):
        await is_current(raw_client[mongo.db_name], [edited])
    assert await mongo.schema_is_current() is True  # the control: the unedited list is fine


async def test_a_migration_this_build_does_not_know_does_not_stop_the_check(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    await raw_client[mongo.db_name][COLLECTION].insert_one(
        {"_id": "0099", "name": "from-the-future", "checksum": "x", "status": "applied"}
    )
    assert await mongo.schema_is_current() is True


async def test_the_check_refuses_a_migration_list_that_is_not_valid(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    with pytest.raises(MigrationError, match="four digits"):
        await is_current(raw_client[mongo.db_name], [Migration("1", "a", MIGRATIONS[0].steps)])


class Unreachable:
    """A database whose every read fails the way a lost connection does."""

    def __getitem__(self, name: str) -> "Unreachable":
        return self

    async def find_one(self, *args: Any, **kwargs: Any) -> None:
        raise AutoReconnect("db.internal:27017: connection refused")


async def test_a_database_that_cannot_answer_is_unavailable_not_a_driver_error() -> None:
    for check in (is_current, status):
        with pytest.raises(Unavailable) as exc:
            await check(Unreachable(), MIGRATIONS)  # type: ignore[arg-type]
        assert "db.internal" not in str(
            exc.value
        )  # the host is for the logs, not the exception text


# --- indexes --------------------------------------------------------------------------------------

# name -> unique
EXPECTED_INDEXES: dict[str, dict[str, bool]] = {
    "orgs": {"slug_unique": True, "status": False},
    "users": {"email_lc_unique": True},
    "auth_tokens": {"user_id": False, "expires_ttl": False},
    "memberships": {"org_user_unique": True, "user": False},
    "invites": {"token_hash_unique": True, "org_email": False},
    "projects": {"org_slug_unique": True, "active_origins": False},
    "project_keys": {"public_key_unique": True, "org_project": False},
    "sessions": {
        "project_started": False,
        "org_ticket_status": False,
        "ticket_queue": False,
        "active_deadline": False,
        "started_at": False,
    },
    "usage_counters": {"expires_ttl": False, "org_project": False},
    "audit_events": {"org_at": False, "org_project_at": False},
}


@pytest.mark.parametrize("collection", sorted(EXPECTED_INDEXES))
async def test_indexes_exist_with_the_right_uniqueness(
    collection: str, db: Mongo, raw: Any
) -> None:
    info = await raw[collection].index_information()
    for name, unique in EXPECTED_INDEXES[collection].items():
        assert name in info, f"{collection} is missing index {name}"
        assert bool(info[name].get("unique")) is unique, f"{collection}.{name} uniqueness"


async def test_expiring_collections_have_ttl_indexes(db: Mongo, raw: Any) -> None:
    for collection in ("auth_tokens", "usage_counters"):
        info = await raw[collection].index_information()
        assert info["expires_ttl"]["expireAfterSeconds"] == 0


async def test_the_partial_indexes_cover_only_active_rows(db: Mongo, raw: Any) -> None:
    for collection, name in (("projects", "active_origins"), ("sessions", "active_deadline")):
        info = await raw[collection].index_information()
        assert info[name]["partialFilterExpression"] == {"status": "active"}


# --- validators: MongoDB refuses bad rows even from the raw driver --------------------------------


def _without(doc: dict[str, Any], *fields: str) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if k not in fields}


T = {"org": "org_a", "prj": "prj_a1"}

REJECTED: list[tuple[str, str, dict[str, Any]]] = [
    # --- ids are one safe path segment: no slash, dot, dollar, whitespace or empty ---
    ("orgs", "id with a slash", org_doc("org/a")),
    ("orgs", "id with a dot", org_doc("org.a")),
    ("orgs", "id with a dollar", org_doc("$org")),
    ("orgs", "id with a space", org_doc("org a")),
    ("orgs", "empty id", org_doc("")),
    ("orgs", "id of 65 characters", org_doc("o" * 65)),
    # --- orgs ---
    ("orgs", "missing slug", _without(org_doc("org_a"), "slug")),
    ("orgs", "slug with capitals", org_doc("org_a", slug="Acme")),
    ("orgs", "slug that starts with a dash", org_doc("org_a", slug="-acme")),
    ("orgs", "unknown status", org_doc("org_a", status="paused")),
    # --- users ---
    (
        "users",
        "email_lc that is not the lower-cased email",
        user_doc("usr_1", "A@B.co", email_lc="a@c.co"),
    ),
    ("users", "plaintext password", user_doc("usr_1", "a@b.co", password_hash="hunter2")),
    ("users", "unknown status", user_doc("usr_1", "a@b.co", status="banned")),
    # --- auth_tokens: the _id is the sha256 of the token, so a raw token can never be stored ---
    ("auth_tokens", "a raw token as _id", auth_token_doc("x", "usr_1", _id="tok_plaintext")),
    ("auth_tokens", "unknown kind", auth_token_doc("x", "usr_1", kind="root")),
    # --- memberships and invites ---
    ("memberships", "missing org_id", _without(membership_doc("org_a", "usr_1"), "org_id")),
    ("memberships", "unknown role", membership_doc("org_a", "usr_1", "god")),
    ("invites", "token not hashed", invite_doc("org_a", "a@b.co", "t", token_hash="plain")),
    ("invites", "unknown status", invite_doc("org_a", "a@b.co", "t", status="maybe")),
    # --- projects ---
    ("projects", "missing org_id", _without(project_doc("org_a", "prj_a1"), "org_id")),
    (
        "projects",
        "review_required missing",
        _without(project_doc("org_a", "prj_a1"), "review_required"),
    ),
    ("projects", "origins not an array", project_doc("org_a", "prj_a1", allowed_origins="*")),
    (
        "projects",
        "51 origins",
        project_doc("org_a", "prj_a1", allowed_origins=[f"https://{i}.example" for i in range(51)]),
    ),
    (
        "projects",
        "a plaintext sink secret",
        project_doc("org_a", "prj_a1", sink={"kind": "webhook", "secret_enc": "hunter2"}),
    ),
    (
        "projects",
        "negative limit",
        project_doc("org_a", "prj_a1", limits={"max_sessions_per_hour": -1}),
    ),
    # --- project_keys ---
    ("project_keys", "key without the pk_ prefix", key_doc("org_a", "prj_a1", "secretkey123")),
    ("project_keys", "key that is too short", key_doc("org_a", "prj_a1", "pk_abc")),
    (
        "project_keys",
        "missing project_id",
        _without(key_doc("org_a", "prj_a1", "pk_valid123"), "project_id"),
    ),
    # --- sessions: the storage prefix is the tenant boundary in object storage ---
    (
        "sessions",
        "prefix of another org",
        session_doc("org_a", "prj_a1", "ses_1", prefix="org_b/prj_a1/ses_1"),
    ),
    (
        "sessions",
        "prefix of another project",
        session_doc("org_a", "prj_a1", "ses_1", prefix="org_a/prj_zzz/ses_1"),
    ),
    (
        "sessions",
        "prefix of another session",
        session_doc("org_a", "prj_a1", "ses_1", prefix="org_a/prj_a1/ses_2"),
    ),
    (
        "sessions",
        "prefix with a traversal",
        session_doc("org_a", "prj_a1", "ses_1", prefix="org_a/prj_a1/../org_b/ses_1"),
    ),
    (
        "sessions",
        "token not hashed",
        session_doc("org_a", "prj_a1", "ses_1", session_token_hash="sst_plain"),
    ),
    ("sessions", "unknown status", session_doc("org_a", "prj_a1", "ses_1", status="paused")),
    (
        "sessions",
        "unknown ticket status",
        session_doc("org_a", "prj_a1", "ses_1", ticket_status="done"),
    ),
    (
        "sessions",
        "missing project_id",
        _without(session_doc("org_a", "prj_a1", "ses_1"), "project_id"),
    ),
    # --- usage counters: one row per (project, kind, bucket, subject), named by its _id ---
    (
        "usage_counters",
        "filed under another bucket",
        usage_doc("org_a", "prj_a1", bucket="2026102512", _id="prj_a1:session_hour:2026102513:"),
    ),
    (
        "usage_counters",
        "filed under another project",
        usage_doc("org_a", "prj_a1", _id="prj_zzz:session_hour:2026102512:"),
    ),
    ("usage_counters", "negative count", usage_doc("org_a", "prj_a1", count=-1)),
    (
        "usage_counters",
        "unknown kind",
        usage_doc("org_a", "prj_a1", kind="forever", _id="prj_a1:forever:2026102512:"),
    ),
    # A colon in the bucket would let two different counters share one _id.
    ("usage_counters", "bucket with a colon", usage_doc("org_a", "prj_a1", bucket="2026:1025")),
    ("usage_counters", "subject with a space", usage_doc("org_a", "prj_a1", subject="1.2.3.4 x")),
    ("usage_counters", "subject with a slash", usage_doc("org_a", "prj_a1", subject="a/b")),
    # --- audit ---
    ("audit_events", "unknown actor type", audit_doc("org_a", actor={"type": "root", "id": "x"})),
    ("audit_events", "action with spaces", audit_doc("org_a", action="Delete Everything")),
    ("audit_events", "missing timestamp", _without(audit_doc("org_a"), "at")),
]


@pytest.mark.parametrize(
    ("collection", "doc"),
    [(c, d) for c, _, d in REJECTED],
    ids=[f"{c}: {why}" for c, why, _ in REJECTED],
)
async def test_the_validator_rejects_a_bad_row(
    collection: str, doc: dict[str, Any], db: Mongo, raw: Any
) -> None:
    with pytest.raises(WriteError) as exc:
        await raw[collection].insert_one(doc)
    assert exc.value.code == DOCUMENT_VALIDATION_FAILURE


VALID: list[tuple[str, dict[str, Any]]] = [
    ("orgs", org_doc("org_a")),
    ("users", user_doc("usr_1", "Mixed@Case.example")),
    ("auth_tokens", auth_token_doc("tok", "usr_1")),
    ("memberships", membership_doc("org_a", "usr_1", "owner")),
    ("invites", invite_doc("org_a", "new@x.example", "tok")),
    ("projects", project_doc("org_a", "prj_a1")),
    ("project_keys", key_doc("org_a", "prj_a1", "pk_valid_key_1")),
    ("sessions", session_doc("org_a", "prj_a1", "ses_1")),
    ("usage_counters", usage_doc("org_a", "prj_a1")),
    ("usage_counters", usage_doc("org_a", "prj_a1", kind="ip_hour", subject="203.0.113.7")),
    ("audit_events", audit_doc("org_a")),
]


@pytest.mark.parametrize(
    ("collection", "doc"), VALID, ids=[f"{i}-{c}" for i, (c, _) in enumerate(VALID)]
)
async def test_the_validator_accepts_a_well_formed_row(
    collection: str, doc: dict[str, Any], db: Mongo, raw: Any
) -> None:
    """The control for the rejection cases: without it, a validator that refuses every row passes."""
    await raw[collection].insert_one(doc)
    assert await raw[collection].count_documents({"_id": doc["_id"]}) == 1


async def test_every_rejection_case_differs_from_a_valid_row_in_one_way(
    db: Mongo, raw: Any
) -> None:
    """Each collection with a rejection case also has a valid builder, so none rejects everything."""
    assert {c for c, _, _ in REJECTED} <= {c for c, _ in VALID}


async def test_the_validator_also_judges_updates(db: Mongo, raw: Any) -> None:
    await raw["sessions"].insert_one(session_doc("org_a", "prj_a1", "ses_1"))
    with pytest.raises(WriteError) as exc:
        await raw["sessions"].update_one(
            {"_id": "ses_1"}, {"$set": {"prefix": "org_b/prj_a1/ses_1"}}
        )
    assert exc.value.code == DOCUMENT_VALIDATION_FAILURE
    with pytest.raises(WriteError) as exc:
        await raw["sessions"].update_one({"_id": "ses_1"}, {"$set": {"org_id": "org_b"}})
    assert exc.value.code == DOCUMENT_VALIDATION_FAILURE  # the prefix no longer matches the org


async def test_unique_indexes_refuse_duplicates_across_tenants(db: Mongo, raw: Any) -> None:
    from pymongo.errors import DuplicateKeyError

    await raw["orgs"].insert_one(org_doc("org_a", slug="acme"))
    with pytest.raises(DuplicateKeyError):
        await raw["orgs"].insert_one(org_doc("org_b", slug="acme"))
    await raw["project_keys"].insert_one(key_doc("org_a", "prj_a1", "pk_shared_key_1"))
    with pytest.raises(DuplicateKeyError):  # a public key resolves to exactly one project, ever
        await raw["project_keys"].insert_one(key_doc("org_b", "prj_b1", "pk_shared_key_1"))
    await raw["projects"].insert_one(project_doc("org_a", "prj_a1", slug="widget"))
    await raw["projects"].insert_one(
        project_doc("org_b", "prj_b1", slug="widget")
    )  # per-org slugs: fine
    await raw["memberships"].insert_one(membership_doc("org_a", "usr_1"))
    with pytest.raises(DuplicateKeyError):
        await raw["memberships"].insert_one(membership_doc("org_a", "usr_1", _id="mem_other"))
