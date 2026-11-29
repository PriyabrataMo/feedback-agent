"""
Migration 0007 (expand): every Linear and GitHub destination gets a connection of its own, and the build that
is still running keeps working, because nothing it reads is changed or removed.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from pymongo import AsyncMongoClient
from pymongo.errors import WriteError
from tenancy_kit import NOW

from app.db import MIGRATIONS, Mongo
from app.db.migrate import apply_pending
from app.db.migrations.m0007_connections import _adopt
from app.integrations.destinations import open_
from app.tenancy.secretbox import SecretBox

ORG = "org_legacy"
BEFORE = MIGRATIONS[:6]  # what the running build knows


def legacy(project: str, dest_id: str, kind: str, auth: str, **over: Any) -> dict[str, Any]:
    """A destination exactly as the build before connections wrote it."""
    return {
        "_id": dest_id,
        "org_id": ORG,
        "project_id": project,
        "kind": kind,
        "status": "active",
        "auth": auth,
        "account": {"id": "acct", "name": "Acme"},
        "config": {},
        "health": {"failures": 0},
        "created_by": "usr_dana",
        "created_at": NOW,
        "updated_at": NOW,
        **over,
    }


def sealed(box: SecretBox, row: dict[str, Any], purpose: str, plain: str) -> str:
    return box.seal(plain, context=f"{row['org_id']}/{row['project_id']}/{row['_id']}/{purpose}")


@pytest.fixture
def box(monkeypatch: pytest.MonkeyPatch) -> SecretBox:
    key = SecretBox.generate_key()
    monkeypatch.setenv(
        "SECRETS_KEY", key
    )  # what the backfill's settings read, as the deploy's env file does
    return SecretBox([key])


async def seeded(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any], box: SecretBox
) -> tuple[Any, dict[str, dict[str, Any]]]:
    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    await apply_pending(database, BEFORE)
    rows: dict[str, dict[str, Any]] = {}

    def add(name: str, row: dict[str, Any], **secrets: str) -> None:
        for field, (purpose, plain) in {
            "secret_enc": ("token", secrets.get("token", "")),
            "refresh_enc": ("refresh", secrets.get("refresh", "")),
        }.items():
            if plain:
                row[field] = sealed(box, row, purpose, plain)
        rows[name] = row

    add(
        "key",
        legacy(
            "prj_1",
            "dst_key",
            "linear",
            "api_key",
            config={"team_id": "t1", "team_name": "Core", "label_ids": ["l1"]},
            health={"failures": 0, "last_ok_at": NOW},
        ),
        token="lin_api_key_value",
    )
    add(
        "oauth",
        legacy("prj_1", "dst_oauth", "linear", "oauth", status="setup", token_expires_at=NOW),
        token="lin_oauth_access",
        refresh="lin_oauth_refresh",
    )
    add(
        "pat",
        legacy(
            "prj_2",
            "dst_pat",
            "github",
            "pat",
            config={"repo": "acme/shop", "repo_id": "9", "labels": ["bug"]},
        ),
        token="github_pat_value",
    )
    add(
        "app",
        legacy(
            "prj_2",
            "dst_app",
            "github",
            "app",
            status="error",
            config={"installation_id": "42", "repo": "acme/shop"},
            health={
                "failures": 2,
                "last_error": "The GitHub App was uninstalled",
                "last_error_at": NOW,
            },
        ),
    )
    add(
        "hook",
        legacy(
            "prj_1",
            "dst_hook",
            "webhook",
            "secret",
            config={"url": "https://hooks.example/in", "events": ["session.completed"]},
        ),
        webhook="x",
    )
    rows["hook"]["secret_enc"] = sealed(box, rows["hook"], "webhook", "whsec_value")
    # A secret that was sealed under another key cannot be opened: it is left with its destination.
    other = SecretBox([SecretBox.generate_key()])
    add("lost", legacy("prj_2", "dst_lost", "linear", "api_key", config={"team_id": "t2"}))
    rows["lost"]["secret_enc"] = sealed(other, rows["lost"], "token", "lin_api_lost")
    await database["destinations"].insert_many(list(rows.values()))
    return database, rows


async def test_each_destination_becomes_a_connection_of_its_own(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any], box: SecretBox
) -> None:
    database, rows = await seeded(fresh_mongo, raw_client, box)
    assert await apply_pending(database, MIGRATIONS) == [m.version for m in MIGRATIONS[6:]]

    conns = {c["_id"]: c async for c in database["connections"].find({})}
    dests = {d["_id"]: d async for d in database["destinations"].find({})}
    assert len(conns) == 4  # key, oauth, pat, app

    def connection_of(dest_id: str) -> dict[str, Any]:
        return conns[dests[dest_id]["connection_id"]]

    key = connection_of("dst_key")
    assert (key["org_id"], key["kind"], key["auth"], key["status"]) == (
        ORG,
        "linear",
        "api_key",
        "active",
    )
    assert key["account"] == {"id": "acct", "name": "Acme"} and key["created_at"] == NOW
    assert key["created_by"] == "usr_dana" and key["health"] == {"last_ok_at": NOW}
    # Re-sealed to the connection (so it is bound to it, not to the destination), and it still opens.
    assert open_(box, key, "secret_enc", "token") == "lin_api_key_value"
    with pytest.raises(Exception, match="wrong_context"):
        box.open(key["secret_enc"], context=f"{ORG}/prj_1/dst_key/token")

    oauth = connection_of("dst_oauth")
    assert open_(box, oauth, "secret_enc", "token") == "lin_oauth_access"
    assert open_(box, oauth, "refresh_enc", "refresh") == "lin_oauth_refresh"
    assert oauth["token_expires_at"] == NOW.replace(tzinfo=UTC)

    pat = connection_of("dst_pat")
    assert (pat["kind"], pat["auth"]) == ("github", "pat") and open_(
        box, pat, "secret_enc", "token"
    ) == "github_pat_value"

    app = connection_of("dst_app")
    assert app["config"] == {"installation_id": "42"} and "secret_enc" not in app
    # An error belongs to the connection now, and the destination is what it was set up to be.
    assert (
        app["status"] == "error" and app["health"]["last_error"] == "The GitHub App was uninstalled"
    )
    assert dests["dst_app"]["status"] == "active" and dests["dst_oauth"]["status"] == "setup"

    # Different destinations never share a connection, and a webhook has none.
    assert len({d["connection_id"] for d in dests.values() if "connection_id" in d}) == 4
    assert "connection_id" not in dests["dst_hook"]
    # What could not be opened is left alone, to be connected again.
    assert (
        "connection_id" not in dests["dst_lost"]
        and dests["dst_lost"]["secret_enc"] == rows["lost"]["secret_enc"]
    )


async def test_the_build_still_running_can_read_and_write_what_it_always_did(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any], box: SecretBox
) -> None:
    database, rows = await seeded(fresh_mongo, raw_client, box)
    await apply_pending(database, MIGRATIONS)

    # Every destination keeps its own sealed credentials, readable with the old context, and its old fields.
    for name in ("key", "oauth", "pat"):
        row = await database["destinations"].find_one({"_id": rows[name]["_id"]})
        assert row["secret_enc"] == rows[name]["secret_enc"] and row["auth"] == rows[name]["auth"]
        assert open_(box, row, "secret_enc", "token")  # the context it was sealed with
    assert (await database["destinations"].find_one({"_id": "dst_key"}))["config"][
        "team_id"
    ] == "t1"

    # The old build still writes destinations without a connection, and OAuth states that name a project.
    later = legacy("prj_3", "dst_later", "linear", "api_key", config={"team_id": "t3"})
    later["secret_enc"] = sealed(box, later, "token", "lin_api_later")
    await database["destinations"].insert_one(later)
    now = datetime.now(UTC)
    await database["oauth_states"].insert_one(
        {
            "_id": "a" * 64,
            "org_id": ORG,
            "project_id": "prj_1",
            "user_id": "usr_dana",
            "provider": "linear",
            "created_at": now,
            "expires_at": now,
        }
    )
    # The new build starts a state for an organisation with no project.
    await database["oauth_states"].insert_one(
        {
            "_id": "b" * 64,
            "org_id": ORG,
            "user_id": "usr_dana",
            "provider": "github",
            "created_at": now,
            "expires_at": now,
        }
    )


async def test_the_backfill_can_be_run_again_and_picks_up_what_the_old_build_made_meanwhile(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any], box: SecretBox
) -> None:
    database, _ = await seeded(fresh_mongo, raw_client, box)
    await apply_pending(database, MIGRATIONS)
    before = [c async for c in database["connections"].find({}).sort("_id")]

    await _adopt(database)  # nothing new: nothing changes, nothing is sealed twice
    assert [c async for c in database["connections"].find({}).sort("_id")] == before

    later = legacy("prj_3", "dst_later", "linear", "api_key", config={"team_id": "t3"})
    later["secret_enc"] = sealed(box, later, "token", "lin_api_later")
    await database["destinations"].insert_one(later)
    await _adopt(database)
    row = await database["destinations"].find_one({"_id": "dst_later"})
    conn = await database["connections"].find_one({"_id": row["connection_id"]})
    assert open_(box, conn, "secret_enc", "token") == "lin_api_later"
    assert await database["connections"].count_documents({}) == len(before) + 1


async def test_the_new_collection_judges_its_rows_like_every_other(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    connections = raw_client[mongo.db_name]["connections"]
    good = {
        "_id": "con_1",
        "org_id": ORG,
        "kind": "linear",
        "auth": "api_key",
        "status": "active",
        "created_at": NOW,
    }
    for bad in (
        {**good, "_id": "con_2", "kind": "jira"},
        {**good, "_id": "con_3", "status": "paused"},
        {**good, "_id": "con_4", "org_id": "../org"},
        {**good, "_id": "con_5", "secret_enc": "plaintext"},
    ):
        with pytest.raises(WriteError):
            await connections.insert_one(bad)
    await connections.insert_one(good)
    destinations = raw_client[mongo.db_name]["destinations"]
    with pytest.raises(WriteError):  # a connection id is an id
        await destinations.insert_one(
            legacy("prj_1", "dst_bad", "linear", "api_key", connection_id="a b")
        )


# --- a key that opens nothing stops the migration; one credential is one connection ------------------


async def _two_keys(database: Any, box: SecretBox) -> None:
    for i in range(2):
        row = legacy(f"prj_{i}", f"dst_{i}", "linear", "api_key", config={"team_id": "t"})
        row["secret_enc"] = sealed(box, row, "token", f"lin_api_{i}")
        await database["destinations"].insert_one(row)


async def test_a_wrong_key_stops_the_migration_and_it_runs_once_the_key_is_right(
    fresh_mongo: Callable[[], Awaitable[Mongo]],
    raw_client: AsyncMongoClient[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db import MigrationError

    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    await apply_pending(database, BEFORE)
    right = SecretBox.generate_key()
    await _two_keys(database, SecretBox([right]))
    monkeypatch.setenv(
        "SECRETS_KEY", SecretBox.generate_key()
    )  # not the key the rows were sealed with

    with pytest.raises(MigrationError, match="none of the 2"):
        await apply_pending(database, MIGRATIONS, lease_seconds=0)
    record = await database["schema_migrations"].find_one({"_id": "0007"})
    assert record["status"] != "applied"
    assert await database["connections"].count_documents({}) == 0

    monkeypatch.setenv("SECRETS_KEY", right)
    assert await apply_pending(database, MIGRATIONS) == [m.version for m in MIGRATIONS[6:]]
    assert await database["destinations"].count_documents({"connection_id": {"$exists": True}}) == 2


async def test_no_key_in_production_stops_the_migration(
    fresh_mongo: Callable[[], Awaitable[Mongo]],
    raw_client: AsyncMongoClient[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.tenancy.secretbox import SecretError

    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    await apply_pending(database, BEFORE)
    await _two_keys(database, SecretBox([SecretBox.generate_key()]))
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SECRETS_KEY", raising=False)
    with pytest.raises(SecretError) as caught:
        await apply_pending(database, MIGRATIONS)
    assert caught.value.reason == "secrets_key_required"
    record = await database["schema_migrations"].find_one({"_id": "0007"})
    assert record["status"] != "applied"


async def test_the_backfill_says_what_it_did_and_the_cli_runs_it_again(
    fresh_mongo: Callable[[], Awaitable[Mongo]],
    raw_client: AsyncMongoClient[Any],
    box: SecretBox,
    mongo_server: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import asyncio

    from app import cli
    from app.config import Settings

    database, _ = await seeded(fresh_mongo, raw_client, box)
    with caplog.at_level("WARNING", logger="app.db.migrations"):
        await apply_pending(database, MIGRATIONS)
    assert "adopted 4 destinations into 4 connections; skipped 1" in caplog.text

    later = legacy("prj_3", "dst_later", "linear", "api_key", config={"team_id": "t3"})
    later["secret_enc"] = sealed(box, later, "token", "lin_api_later")
    await database["destinations"].insert_one(later)
    monkeypatch.setenv("MONGODB_URI", mongo_server.uri)
    monkeypatch.setenv("MONGODB_DB", database.name)
    await cli.adopt_connections(await asyncio.to_thread(Settings.from_env))
    assert "'adopted': 1, 'connections': 1, 'skipped': 1" in capsys.readouterr().out
    assert (await database["destinations"].find_one({"_id": "dst_later"}))["connection_id"]


async def test_one_organisations_destinations_with_the_same_credential_share_a_connection(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any], box: SecretBox
) -> None:
    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    await apply_pending(database, BEFORE)
    rows = [
        legacy(f"prj_{i}", f"dst_key_{i}", "linear", "api_key", config={"team_id": "t"})
        for i in range(25)
    ]
    other_org = {**legacy("prj_x", "dst_key_x", "linear", "api_key"), "org_id": "org_other"}
    other_key = legacy("prj_y", "dst_key_y", "linear", "api_key")
    apps = [
        legacy(f"prj_{i}", f"dst_app_{i}", "github", "app", config={"installation_id": "42"})
        for i in range(3)
    ]
    for row in [*rows, other_org]:
        row["secret_enc"] = sealed(box, row, "token", "lin_api_same")
    other_key["secret_enc"] = sealed(box, other_key, "token", "lin_api_other")
    await database["destinations"].insert_many([*rows, other_org, other_key, *apps])

    await apply_pending(database, MIGRATIONS)
    conns = {c["_id"]: c async for c in database["connections"].find({})}
    dests = {d["_id"]: d async for d in database["destinations"].find({})}
    shared = {dests[r["_id"]]["connection_id"] for r in rows}
    assert len(shared) == 1 and len({dests[r["_id"]]["connection_id"] for r in apps}) == 1
    [key] = shared
    assert open_(box, conns[key], "secret_enc", "token") == "lin_api_same"
    # Another organisation's copy of the key, and another key, are connections of their own.
    assert dests["dst_key_x"]["connection_id"] not in shared
    assert dests["dst_key_y"]["connection_id"] not in shared
    assert len(conns) == 4
