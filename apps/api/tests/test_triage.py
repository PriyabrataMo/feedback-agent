"""
Triage: a session's state, assignee and priority; the list's filters for each; the bulk change; the counts; and
the migration and indexes behind them. A change and its audit events are one transaction, setting what is already
there writes nothing, only a member (or a token holding `sessions:write`) may change anything, and a session of
another organisation is a 404. A row from before triage has none of the three fields and reads as `new`.
"""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from mongo_spy import CommandSpy
from pymongo import AsyncMongoClient
from pymongo.errors import WriteError
from tenancy_kit import NOW, Member, World, add_member, session_doc
from test_mcp import call, make_token
from test_sessions_list import at, found, listing, stage_names

from app import sessions
from app.db import MIGRATIONS, Mongo
from app.db.migrate import apply_pending, is_current
from app.db.migrations import m0010_triage
from app.state import Services
from app.tenancy import triage as triage_rules
from app.tenancy.recordings import session_of

STATES = [None, "new", "triaged", "in_progress", "resolved", "ignored"]  # None: no field at all
PRIORITIES = ["urgent", "high", None, "low", "medium"]


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def url(world: World, tail: str = "") -> str:
    return f"/api/v1/orgs/{world.a.org_id}/sessions{tail}"


async def patch(
    client: httpx.AsyncClient, world: World, sid: str, body: Any, token: str | None = None
) -> httpx.Response:
    return await client.patch(
        url(world, f"/{sid}"), json=body, headers=bearer(token or world.a.token)
    )


async def bulk(
    client: httpx.AsyncClient, world: World, body: Any, token: str | None = None
) -> httpx.Response:
    return await client.post(url(world, "/bulk"), json=body, headers=bearer(token or world.a.token))


async def stored(world: World, sid: str) -> dict[str, Any]:
    row = await world.raw["sessions"].find_one({"_id": sid})
    assert row is not None
    return row


async def events(world: World, sid: str) -> list[dict[str, Any]]:
    return await world.raw["audit_events"].find({"target.session_id": sid}).to_list(None)


async def seed_triaged(world: World, n: int = 60) -> Member:
    """
    Sessions of alpha in every combination of the three fields (60 is the least common multiple of their cycles),
    some with none of them: the shape every row had before triage. Returns a second member, who has some.
    """
    a = world.a
    other = await add_member(world.raw, a, "member")
    owners = [a.user_id, other.user_id, None, "absent"]
    rows = []
    for i in range(n):
        extra: dict[str, Any] = {}
        if (state := STATES[i % 6]) is not None:
            extra["triage"] = state
        if (who := owners[i % 4]) != "absent":
            extra["assignee_id"] = who  # None is a null, which also means nobody has it
        if (priority := PRIORITIES[i % 5]) is not None:
            extra["priority"] = priority
        rows.append(
            session_doc(
                a.org_id,
                (a.project_id, a.project2_id)[i % 2],
                f"ses_tri_{i:03d}",
                status=("ended", "ended", "abandoned", "active")[i % 4],
                started_at=at(i // 3),  # three at a time share a timestamp
                **extra,
            )
        )
    await world.raw["sessions"].insert_many(rows)
    return other


async def truth(world: World, **f: Any) -> list[str]:
    """The answer worked out from the stored rows with plain Python: the ground truth."""
    rows = await world.raw["sessions"].find({"org_id": world.a.org_id}).to_list(None)

    def keep(row: dict[str, Any]) -> bool:
        state = row.get("triage") or "new"
        if (want := f.get("triage")) and state not in (
            triage_rules.OPEN_STATES if want == "open" else (want,)
        ):
            return False
        if (want := f.get("assignee")) and row.get("assignee_id") != {
            "me": world.a.user_id,
            "none": None,
        }.get(want, want):
            return False
        if (want := f.get("priority")) and row.get("priority") != (
            None if want == "none" else want
        ):
            return False
        if (want := f.get("status")) and row["status"] != want:
            return False
        return not (want := f.get("project")) or row["project_id"] == want

    chosen = sorted((r for r in rows if keep(r)), key=lambda r: (r["started_at"], r["_id"]))
    return [r["_id"] for r in (chosen if f.get("order") == "asc" else chosen[::-1])]


# --- one session ------------------------------------------------------------------------------------


async def test_a_session_from_before_triage_reads_as_new_unassigned_and_without_priority(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    assert "triage" not in await stored(world, sid)  # what an old build wrote
    body = (await client.get(url(world, f"/{sid}"), headers=bearer(world.a.token))).json()
    assert (body["triage"], body["assigneeId"], body["priority"]) == ("new", None, None)
    row = (await listing(client, world, limit=1))["sessions"][0]
    assert (row["triage"], row["assigneeId"], row["priority"]) == ("new", None, None)


async def test_a_member_triages_a_session_and_each_changed_field_is_audited(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    member = await add_member(world.raw, world.a, "member")
    change = {"triage": "in_progress", "assigneeId": member.user_id, "priority": "high"}
    answer = await patch(client, world, sid, change, member.token)
    assert answer.status_code == 200
    assert answer.json() == {"id": sid, **change}
    row = await stored(world, sid)
    assert (row["triage"], row["assignee_id"], row["priority"]) == (
        "in_progress",
        member.user_id,
        "high",
    )
    by_action = {e["action"]: e for e in await events(world, sid)}
    assert len(await events(world, sid)) == 3
    assert by_action["session.triaged"]["meta"] == {"from": "new", "to": "in_progress"}
    assert by_action["session.assigned"]["meta"] == {"from": None, "to": member.user_id}
    assert by_action["session.prioritized"]["meta"] == {"from": None, "to": "high"}
    for event in by_action.values():
        assert event["actor"] == {"type": "user", "id": member.user_id}
        assert event["project_id"] == world.a.project_id and "via" not in event
    read = (await client.get(url(world, f"/{sid}"), headers=bearer(world.a.token))).json()
    assert (read["triage"], read["assigneeId"], read["priority"]) == (
        "in_progress",
        member.user_id,
        "high",
    )


async def test_setting_what_is_already_there_changes_and_audits_nothing(
    client: httpx.AsyncClient, world: World
):
    sid, other = world.a.session_ids[1], world.a.session_ids[2]
    assert (await patch(client, world, sid, {"triage": "triaged"})).status_code == 200
    count = await world.raw["audit_events"].count_documents({"org_id": world.a.org_id})
    again = await patch(client, world, sid, {"triage": "triaged"})
    assert again.status_code == 200 and again.json()["triage"] == "triaged"
    assert await world.raw["audit_events"].count_documents({"org_id": world.a.org_id}) == count
    # `new`, nobody and no priority are what an untouched session already is: no write at all.
    untouched = await patch(
        client, world, other, {"triage": "new", "assigneeId": None, "priority": None}
    )
    assert untouched.json() == {"id": other, "triage": "new", "assigneeId": None, "priority": None}
    assert "triage" not in await stored(world, other) and await events(world, other) == []


async def test_a_change_clears_the_assignee_and_the_priority(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    await patch(client, world, sid, {"assigneeId": world.a.user_id, "priority": "urgent"})
    cleared = await patch(client, world, sid, {"assigneeId": None, "priority": None})
    assert cleared.json() == {"id": sid, "triage": "new", "assigneeId": None, "priority": None}
    row = await stored(world, sid)
    assert row["assignee_id"] is None and row["priority"] is None
    metas = [(e["action"], e["meta"]) for e in await events(world, sid)]
    assert sorted(metas, key=str) == sorted(
        [
            ("session.assigned", {"from": None, "to": world.a.user_id}),
            ("session.assigned", {"from": world.a.user_id, "to": None}),
            ("session.prioritized", {"from": None, "to": "urgent"}),
            ("session.prioritized", {"from": "urgent", "to": None}),
        ],
        key=str,
    )


async def test_the_assignee_must_be_a_member_of_this_organisation(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    for who in (world.b.user_id, "usr_nobody", "not an id!", 7):
        answer = await patch(client, world, sid, {"triage": "triaged", "assigneeId": who})
        assert_error(answer, 422, "invalid_assignee")
    row = await stored(world, sid)
    assert "triage" not in row and "assignee_id" not in row  # nothing was half done
    assert await events(world, sid) == []


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"triage": "done"}, "invalid_triage"),
        ({"triage": None}, "invalid_triage"),
        ({"triage": ["new"]}, "invalid_triage"),
        ({"priority": "p1"}, "invalid_priority"),
        ({"priority": 1}, "invalid_priority"),
        ({}, "invalid"),
        ({"status": "ended"}, "invalid"),
        ({"triage": "new", "extra": 1}, "invalid"),
        (["triage"], "invalid"),
    ],
)
async def test_a_bad_change_is_refused(
    client: httpx.AsyncClient, world: World, body: Any, code: str
):
    assert_error(await patch(client, world, world.a.session_ids[1], body), 422, code)
    assert await events(world, world.a.session_ids[1]) == []


async def test_a_viewer_cannot_triage_and_a_token_needs_sessions_write(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    viewer = await add_member(world.raw, world.a, "viewer")
    assert_error(
        await patch(client, world, sid, {"triage": "triaged"}, viewer.token), 403, "forbidden"
    )
    assert_error(
        await bulk(client, world, {"ids": [sid], "triage": "triaged"}, viewer.token),
        403,
        "forbidden",
    )
    reader, _ = await make_token(client, world, "sessions:read")
    assert_error(
        await patch(client, world, sid, {"triage": "triaged"}, reader), 403, "insufficient_scope"
    )
    refused = await bulk(client, world, {"ids": [sid], "triage": "triaged"}, reader)
    assert_error(refused, 403, "insufficient_scope")
    assert "triage" not in await stored(world, sid)
    writer, token_id = await make_token(client, world, "sessions:write")
    assert (await patch(client, world, sid, {"triage": "triaged"}, writer)).status_code == 200
    (event,) = await events(world, sid)
    assert event["via"] == {"type": "api_token", "id": token_id}  # the change names the token
    assert event["actor"] == {"type": "user", "id": world.a.user_id}
    assert (await stored(world, sid))["triage"] == "triaged"


async def test_another_organisations_session_is_a_404_and_stays_as_it_was(
    client: httpx.AsyncClient, world: World
):
    theirs = world.b.session_ids[1]
    for sid in (theirs, "ses_nope", "not valid!"):
        assert_error(await patch(client, world, sid, {"triage": "resolved"}), 404, "not_found")
    assert "triage" not in await stored(world, theirs)
    assert await world.raw["audit_events"].count_documents({"target.session_id": theirs}) == 0


# --- several sessions -------------------------------------------------------------------------------


async def test_a_bulk_change_updates_what_differs_and_reports_the_rest(
    client: httpx.AsyncClient, world: World
):
    ids = list(world.a.session_ids)
    first = await bulk(client, world, {"ids": ids, "triage": "resolved", "priority": "low"})
    assert first.status_code == 200
    assert first.json() == {"updated": 3, "unchanged": 0, "missing": []}
    assert {(await stored(world, i))["triage"] for i in ids} == {"resolved"}
    again = await bulk(client, world, {"ids": ids, "triage": "resolved"})
    assert again.json() == {"updated": 0, "unchanged": 3, "missing": []}
    # One that differs twice over, one of another organisation, one that is not there, and a repeat.
    theirs = world.b.session_ids[1]
    mixed = await bulk(
        client, world, {"ids": [ids[0], theirs, "ses_nope", ids[0], ids[1]], "priority": "urgent"}
    )
    assert mixed.json() == {"updated": 2, "unchanged": 0, "missing": [theirs, "ses_nope"]}
    assert "priority" not in await stored(
        world, theirs
    )  # another organisation's row is not touched
    # One event for each field of each session that really changed, marked as part of a bulk change.
    metas = [e["meta"] for e in await events(world, ids[2])]
    assert sorted(m["to"] for m in metas) == ["low", "resolved"] and all(
        m["bulk"] is True for m in metas
    )
    assert len(await events(world, ids[0])) == 3  # resolved, low, then urgent
    assert await world.raw["audit_events"].count_documents({"meta.bulk": True}) == 8


async def test_a_bulk_change_with_an_unknown_assignee_changes_nothing(
    client: httpx.AsyncClient, world: World
):
    ids = list(world.a.session_ids)
    answer = await bulk(
        client, world, {"ids": ids, "triage": "triaged", "assigneeId": world.b.user_id}
    )
    assert_error(answer, 422, "invalid_assignee")
    assert ["triage" in await stored(world, i) for i in ids] == [
        False
    ] * 3  # one transaction: all or none
    assert await world.raw["audit_events"].count_documents({"action": "session.triaged"}) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"ids": [], "triage": "new"},
        {"ids": ["ses_x"] * 101, "triage": "new"},
        {"ids": "ses_x", "triage": "new"},
        {"ids": ["not valid!"], "triage": "new"},
        {"ids": [7], "triage": "new"},
        {"triage": "new"},
    ],
)
async def test_bulk_ids_are_one_to_a_hundred_valid_ids(
    client: httpx.AsyncClient, world: World, body: dict[str, Any]
):
    assert_error(await bulk(client, world, body), 422, "invalid_ids")


async def test_a_bulk_change_needs_something_to_change(client: httpx.AsyncClient, world: World):
    ids = list(world.a.session_ids)
    assert_error(await bulk(client, world, {"ids": ids}), 422, "invalid")
    assert_error(await bulk(client, world, {"ids": ids, "triage": "done"}), 422, "invalid_triage")


# --- the list's filters -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filters",
    [
        {"triage": "new"},
        {"triage": "open"},
        {"triage": "triaged"},
        {"triage": "in_progress"},
        {"triage": "resolved"},
        {"triage": "ignored"},
        {"assignee": "me"},
        {"assignee": "none"},
        {"assignee": "usr_alpha_member"},
        {"priority": "urgent"},
        {"priority": "low"},
        {"priority": "none"},
        {"triage": "open", "assignee": "me"},
        {"triage": "new", "status": "ended"},
        {"triage": "ignored", "project": "prj_alpha_2"},
        {"assignee": "me", "priority": "high", "triage": "triaged"},
        {"triage": "open", "order": "asc"},
        {"assignee": "none", "priority": "none", "order": "asc"},
    ],
    ids=lambda f: "&".join(f"{k}={v}" for k, v in f.items()),
)
async def test_each_filter_matches_the_rows_a_plain_reading_of_them_says(
    client: httpx.AsyncClient, world: World, filters: dict[str, str]
):
    await seed_triaged(world)
    want = await truth(world, **filters)
    assert 0 < len(want) < 64  # a real narrowing, not everything or nothing
    assert await found(client, world, **filters) == want  # seven a page, in either order
    assert (await listing(client, world, limit=7, **filters))["total"] == len(want)


async def test_a_bad_filter_is_refused_and_another_organisation_is_not_in_the_answer(
    client: httpx.AsyncClient, world: World
):
    headers = bearer(world.a.token)
    answer = await client.get(url(world), params={"assignee": "not valid!"}, headers=headers)
    assert_error(answer, 422, "invalid_assignee")
    for params in ({"triage": "done"}, {"priority": "p1"}):
        assert_error(await client.get(url(world), params=params, headers=headers), 422, "invalid")
    # Bravo's owner may have bravo's sessions, never alpha's: the filter is inside alpha's scope.
    await world.raw["sessions"].update_many(
        {"org_id": world.b.org_id}, {"$set": {"assignee_id": world.b.user_id}}
    )
    other = await listing(client, world, assignee=world.b.user_id, limit=50)
    assert other["sessions"] == [] and other["total"] == 0


# --- the counts -------------------------------------------------------------------------------------


async def counts(
    client: httpx.AsyncClient, world: World, token: str | None = None
) -> dict[str, Any]:
    answer = await client.get(url(world, "/counts"), headers=bearer(token or world.a.token))
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


async def test_the_counts_are_the_new_sessions_and_the_open_ones_that_are_mine(
    client: httpx.AsyncClient, world: World
):
    other = await seed_triaged(world)
    new = len(await truth(world, triage="new"))
    mine = len(await truth(world, triage="open", assignee="me"))
    assert 0 < mine < new
    assert await counts(client, world) == {"new": new, "mine": mine, "capped": False}
    # A resolved session that is mine is no longer work; reopening it makes it so again.
    resolved_mine = (await truth(world, triage="resolved", assignee="me"))[0]
    await patch(client, world, resolved_mine, {"triage": "in_progress"})
    assert (await counts(client, world))["mine"] == mine + 1
    # It is the caller's own count: the other member's is theirs.
    theirs = len(await truth(world, triage="open", assignee=other.user_id))
    assert 0 < theirs != mine + 1
    assert (await counts(client, world, other.token))["mine"] == theirs


async def test_a_count_stops_at_its_cap_and_says_so(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
):
    await seed_triaged(world)
    monkeypatch.setattr(triage_rules, "COUNT_CAP", 4)
    body = await counts(client, world)
    assert body["new"] == 4 and body["capped"] is True


async def test_the_counts_need_sessions_read_and_never_count_another_organisation(
    client: httpx.AsyncClient, world: World
):
    reader, _ = await make_token(client, world, "sessions:read")
    before = await counts(client, world, reader)
    assert before == {
        "new": 4,
        "mine": 0,
        "capped": False,
    }  # the seeded sessions, all from before triage
    await world.raw["sessions"].insert_many(
        [session_doc(world.b.org_id, world.b.project_id, f"ses_bravo_new_{i}") for i in range(5)]
    )
    assert await counts(client, world, reader) == before
    nothing, _ = await make_token(client, world, "projects:read")
    refused = await client.get(url(world, "/counts"), headers=bearer(nothing))
    assert_error(refused, 403, "insufficient_scope")


# --- an agent ---------------------------------------------------------------------------------------


async def test_an_agent_triages_through_the_mcp_tools_and_the_audit_log_names_its_token(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    secret, token_id = await make_token(client, world, "sessions:write")
    failed, text = await call(
        client, secret, "update_session", {"session_id": sid, "triage": "triaged"}
    )
    assert not failed and json.loads(text)["triage"] == "triaged"
    failed, text = await call(client, secret, "list_sessions", {"triage": "triaged"})
    assert not failed and [s["id"] for s in json.loads(text)["sessions"]] == [sid]
    failed, text = await call(
        client, secret, "bulk_update_sessions", {"ids": [sid], "priority": "low"}
    )
    assert not failed and json.loads(text)["updated"] == 1
    failed, text = await call(client, secret, "get_session_triage_counts", {})
    assert not failed and json.loads(text) == {"new": 3, "mine": 0, "capped": False}
    assert {e["via"]["id"] for e in await events(world, sid)} == {token_id}


# --- the schema, the migration and the indexes ------------------------------------------------------


def test_the_lists_the_migration_validates_with_are_the_ones_the_application_uses():
    # The migration keeps its own copy: it must never change once applied. A new state needs a new migration.
    assert m0010_triage.TRIAGE == sessions.TRIAGE_STATES
    assert m0010_triage.PRIORITIES == sessions.PRIORITIES
    assert m0010_triage.MIGRATION.version == "0010" and m0010_triage.MIGRATION in MIGRATIONS


async def test_the_database_itself_refuses_a_bad_triage_value(world: World):
    sid = world.a.session_ids[1]
    for field, value in (
        ("triage", "done"),
        ("triage", None),
        ("priority", "p1"),
        ("assignee_id", "not an id!"),
    ):
        with pytest.raises(WriteError):
            await world.raw["sessions"].update_one({"_id": sid}, {"$set": {field: value}})
    await world.raw["sessions"].update_one(
        {"_id": sid}, {"$set": {"triage": "resolved", "assignee_id": None, "priority": None}}
    )
    assert (await stored(world, sid))["triage"] == "resolved"


async def test_the_migration_keeps_old_sessions_valid_and_reads_them_as_new(
    fresh_mongo: Callable[[], Awaitable[Mongo]], raw_client: AsyncMongoClient[Any]
):
    """A database migrated up to the one before holds sessions as the running build writes them; 0010 must not mind."""
    mongo = await fresh_mongo()
    database = raw_client[mongo.db_name]
    before = [m for m in MIGRATIONS if m.version < "0010"]
    await apply_pending(database, before)
    # The old build's rows: no triage fields, and (since 0002) no session token hash, but upload counters.
    old = session_doc("org_old", "prj_old", "ses_old_1", status="ended", event_segments=2)
    del old["session_token_hash"]
    await database["sessions"].insert_one(old)
    # Up to 0010 only: the later migrations have tests of their own.
    assert await apply_pending(database, [m for m in MIGRATIONS if m.version <= "0010"]) == ["0010"]
    row = await database["sessions"].find_one({"_id": "ses_old_1"})
    assert row == old  # nothing was rewritten or backfilled
    assert (session_of(row).triage, session_of(row).assignee_id, session_of(row).priority) == (
        "new",
        None,
        None,
    )
    found_new = (
        await database["sessions"].find({"triage": triage_rules.triage_filter("new")}).to_list(None)
    )
    assert [r["_id"] for r in found_new] == ["ses_old_1"]
    # The row still validates (a write to it is checked against the whole schema), and so does a new one the
    # old build writes after the migration ran. The old build itself still starts: 0010 is one it ignores.
    await database["sessions"].update_one({"_id": "ses_old_1"}, {"$set": {"media_urls": 1}})
    newer = session_doc("org_old", "prj_old", "ses_old_2", started_at=NOW)
    del newer["session_token_hash"]
    await database["sessions"].insert_one(newer)
    assert await is_current(database, before) is True
    with pytest.raises(WriteError):
        await database["sessions"].update_one({"_id": "ses_old_2"}, {"$set": {"priority": "p1"}})
    assert "saved_views" in await database.list_collection_names()


async def test_the_migration_adds_the_triage_indexes(world: World):
    keys = {
        name: [field for field, _ in info["key"]]
        for name, info in (await world.raw["sessions"].index_information()).items()
    }
    order = ["started_at", "_id"]
    assert keys["org_triage_started_id"] == ["org_id", "triage", *order]
    assert keys["project_triage_started_id"] == ["org_id", "project_id", "triage", *order]
    assert keys["org_assignee_started_id"] == ["org_id", "assignee_id", *order]
    assert keys["org_priority_started_id"] == ["org_id", "priority", *order]
    assert "org_started_id" in keys  # the list's own, from 0006, is still there


async def test_every_triage_filter_reads_rows_in_index_order(
    client: httpx.AsyncClient, world: World, spy: CommandSpy
):
    """Asks the server how it ran the queries the route really sent: no sort of a pile, no scan of everything."""
    await seed_triaged(world, 300)
    page = 10
    shapes: dict[str, dict[str, Any]] = {
        "new": {"triage": "new"},
        "open": {"triage": "open"},
        "resolved": {"triage": "resolved"},
        "resolved, oldest first": {"triage": "resolved", "order": "asc"},
        "a project's ignored": {"triage": "ignored", "project": world.a.project2_id},
        "mine": {"assignee": "me"},
        "someone's": {"assignee": "usr_alpha_member"},
        "nobody's": {"assignee": "none"},
        "urgent": {"priority": "urgent"},
        "no priority": {"priority": "none"},
    }
    for label, params in shapes.items():
        spy.reset()
        await listing(client, world, limit=page, **params)
        sent = [e for e in spy.events if e.command == "find" and e.collection == "sessions"]
        assert len(sent) == 1, label
        plan = await world.raw.command(
            {
                "explain": {
                    "find": "sessions",
                    "filter": sent[0].filter,
                    "sort": sent[0].sort,
                    "limit": sent[0].limit,
                },
                "verbosity": "executionStats",
            }
        )
        stages = stage_names(plan["queryPlanner"]["winningPlan"])
        assert "SORT" not in stages, (label, stages)  # SORT_MERGE of ordered index scans is fine
        assert "COLLSCAN" not in stages, (label, stages)
        examined = plan["executionStats"]["totalDocsExamined"]
        assert examined <= 4 * (page + 1), (label, examined)
