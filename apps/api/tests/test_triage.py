"""
Triage: a session's state, assignee and priority; the list's filters for each; the bulk change; the counts the
tabs show; and the indexes behind them. A change and its audit events are one transaction, setting what is already
there writes nothing, only a member (or a token holding `sessions:write`) may change anything, and a session of
another organisation is a 404. A row from before triage has none of the three fields and reads as `new`.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from mongo_spy import CommandSpy
from pymongo.errors import WriteError
from tenancy_kit import World, add_member, session_doc
from test_mcp import call, make_token
from test_sessions_list import at, found, listing, stage_names

from app import sessions
from app.db.migrations import m0011_triage
from app.state import Services
from app.tenancy import triage as triage_rules

STATES = [None, "new", "triaged", "in_progress", "resolved", "ignored"]  # None: the field is not there at all
PRIORITIES = ["urgent", "high", None, "low", "medium"]


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def url(world: World, tail: str = "") -> str:
    return f"/api/v1/orgs/{world.a.org_id}/sessions{tail}"


async def patch(
    client: httpx.AsyncClient,
    world: World,
    session_id: str,
    body: dict[str, Any],
    token: str | None = None,
) -> httpx.Response:
    return await client.patch(
        url(world, f"/{session_id}"), json=body, headers=bearer(token or world.a.token)
    )


async def bulk(
    client: httpx.AsyncClient, world: World, body: dict[str, Any], token: str | None = None
) -> httpx.Response:
    return await client.post(url(world, "/bulk"), json=body, headers=bearer(token or world.a.token))


async def stored(world: World, session_id: str) -> dict[str, Any]:
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row is not None
    return row


async def events(world: World, session_id: str) -> list[dict[str, Any]]:
    return await world.raw["audit_events"].find({"target.session_id": session_id}).to_list(None)


async def seed_triaged(world: World, n: int = 60) -> str:
    """
    Sessions of alpha in every combination of the three fields (60 is the least common multiple of their cycles),
    some with none of them: the shape every row had before triage. Returns the id of a second member.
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
    return other.user_id


async def truth(world: World, **f: Any) -> list[str]:
    """The answer worked out from the stored rows with plain Python: the ground truth."""
    rows = await world.raw["sessions"].find({"org_id": world.a.org_id}).to_list(None)
    mine = world.a.user_id

    def keep(row: dict[str, Any]) -> bool:
        state = row.get("triage") or "new"
        if (want := f.get("triage")) and state not in (
            triage_rules.OPEN_STATES if want == "open" else (want,)
        ):
            return False
        if want := f.get("assignee"):
            if row.get("assignee_id") != {"me": mine, "none": None}.get(want, want):
                return False
        if want := f.get("priority"):
            if row.get("priority") != (None if want == "none" else want):
                return False
        if (want := f.get("status")) and row["status"] not in (
            {"abandoned", "cancelled"} if want == "abandoned" else {want}
        ):
            return False
        return not (want := f.get("project")) or row["project_id"] == want

    way = f.get("order") != "asc"
    chosen = sorted((r for r in rows if keep(r)), key=lambda r: (r["started_at"], r["_id"]))
    return [r["_id"] for r in (chosen[::-1] if way else chosen)]


# --- one session ------------------------------------------------------------------------------------


async def test_a_session_from_before_triage_reads_as_new_unassigned_and_without_priority(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    assert "triage" not in await stored(world, sid)  # what an old build wrote
    answer = await client.get(url(world, f"/{sid}"), headers=bearer(world.a.token))
    body = answer.json()
    assert (body["triage"], body["assigneeId"], body["priority"]) == ("new", None, None)
    row = (await listing(client, world, limit=1))["sessions"][0]
    assert (row["triage"], row["assigneeId"], row["priority"]) == ("new", None, None)


async def test_a_member_triages_a_session_and_each_changed_field_is_audited(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    member = await add_member(world.raw, world.a, "member")
    answer = await patch(
        client,
        world,
        sid,
        {"triage": "in_progress", "assigneeId": member.user_id, "priority": "high"},
        member.token,
    )
    want = {"id": sid, "triage": "in_progress", "assigneeId": member.user_id, "priority": "high"}
    assert answer.status_code == 200 and answer.json() == want
    row = await stored(world, sid)
    assert (row["triage"], row["assignee_id"], row["priority"]) == (
        "in_progress",
        member.user_id,
        "high",
    )
    by_action = {e["action"]: e for e in await events(world, sid)}
    assert set(by_action) == {"session.triaged", "session.assigned", "session.prioritized"}
    assert by_action["session.triaged"]["meta"] == {"from": "new", "to": "in_progress"}
    assert by_action["session.assigned"]["meta"] == {"from": None, "to": member.user_id}
    assert by_action["session.prioritized"]["meta"] == {"from": None, "to": "high"}
    for event in by_action.values():
        assert event["actor"] == {"type": "user", "id": member.user_id}
        assert event["project_id"] == world.a.project_id and "via" not in event
    # The same answer when read back.
    read = await client.get(url(world, f"/{sid}"), headers=bearer(world.a.token))
    assert (read.json()["triage"], read.json()["assigneeId"]) == ("in_progress", member.user_id)


async def test_setting_what_is_already_there_changes_and_audits_nothing(
    client: httpx.AsyncClient, world: World
):
    sid, other = world.a.session_ids[1], world.a.session_ids[2]
    assert (await patch(client, world, sid, {"triage": "triaged"})).status_code == 200
    count = await world.raw["audit_events"].count_documents({"org_id": world.a.org_id})
    again = await patch(client, world, sid, {"triage": "triaged"})
    assert again.status_code == 200 and again.json()["triage"] == "triaged"
    assert await world.raw["audit_events"].count_documents({"org_id": world.a.org_id}) == count
    # `new` is what an untouched session already is: no write at all, not even of the field.
    untouched = await patch(client, world, other, {"triage": "new", "assigneeId": None})
    assert untouched.json() == {"id": other, "triage": "new", "assigneeId": None, "priority": None}
    assert "triage" not in await stored(world, other) and await events(world, other) == []


async def test_a_change_can_clear_the_assignee_and_the_priority(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    await patch(client, world, sid, {"assigneeId": world.a.user_id, "priority": "urgent"})
    cleared = await patch(client, world, sid, {"assigneeId": None, "priority": None})
    assert cleared.json() == {"id": sid, "triage": "new", "assigneeId": None, "priority": None}
    row = await stored(world, sid)
    assert row["assignee_id"] is None and row["priority"] is None
    metas = {e["action"]: e["meta"] for e in await events(world, sid)}
    assert metas["session.assigned"] in ({"from": None, "to": world.a.user_id}, {"from": world.a.user_id, "to": None})
    cleared_events = [e for e in await events(world, sid) if e["meta"]["to"] is None]
    assert {e["action"] for e in cleared_events} == {"session.assigned", "session.prioritized"}


async def test_the_assignee_must_be_a_member_of_this_organisation(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    for who in (world.b.user_id, "usr_nobody", "not an id!", 7):
        answer = await patch(client, world, sid, {"triage": "triaged", "assigneeId": who})
        assert_error(answer, 422, "invalid_assignee", field="assigneeId")
    row = await stored(world, sid)
    assert "triage" not in row and "assignee_id" not in row  # nothing was half done
    assert await events(world, sid) == []


@pytest.mark.parametrize(
    ("body", "code", "field"),
    [
        ({"triage": "done"}, "invalid_triage", "triage"),
        ({"triage": None}, "invalid_triage", "triage"),
        ({"triage": ["new"]}, "invalid_triage", "triage"),
        ({"priority": "p1"}, "invalid_priority", "priority"),
        ({"priority": 1}, "invalid_priority", "priority"),
        ({}, "invalid", None),
        ({"status": "ended"}, "invalid", None),
        ({"triage": "new", "extra": 1}, "invalid", None),
    ],
)
async def test_a_bad_change_is_refused_and_says_what_is_allowed(
    client: httpx.AsyncClient, world: World, body: dict[str, Any], code: str, field: str | None
):
    answer = await patch(client, world, world.a.session_ids[1], body)
    details = {"field": field} if field else {}
    if code == "invalid_triage":
        details["allowed"] = list(sessions.TRIAGE_STATES)
    if code == "invalid_priority":
        details["allowed"] = list(sessions.PRIORITIES)
    assert_error(answer, 422, code, **details)


async def test_a_viewer_cannot_triage_and_a_token_needs_sessions_write(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    viewer = await add_member(world.raw, world.a, "viewer")
    assert_error(await patch(client, world, sid, {"triage": "triaged"}, viewer.token), 403, "forbidden")
    reader, _ = await make_token(client, world, "sessions:read")
    refused = await patch(client, world, sid, {"triage": "triaged"}, reader)
    assert_error(refused, 403, "insufficient_scope", requiredScope="sessions:write")
    assert_error(await bulk(client, world, {"ids": [sid], "triage": "triaged"}, reader), 403, "insufficient_scope")
    writer, token_id = await make_token(client, world, "sessions:write")
    assert (await patch(client, world, sid, {"triage": "triaged"}, writer)).status_code == 200
    (event,) = await events(world, sid)
    assert event["via"] == {"type": "api_token", "id": token_id}  # the change names the token
    assert event["actor"] == {"type": "user", "id": world.a.user_id}
    assert await stored(world, sid) | {"triage": "triaged"} == await stored(world, sid)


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
    # Once more: nothing differs. Then one that differs, one of another organisation, one that is not there.
    assert (await bulk(client, world, {"ids": ids, "triage": "resolved"})).json() == {
        "updated": 0,
        "unchanged": 3,
        "missing": [],
    }
    theirs = world.b.session_ids[1]
    mixed = await bulk(
        client,
        world,
        {"ids": [ids[0], theirs, "ses_nope", ids[0], ids[1]], "priority": "urgent"},
    )
    assert mixed.json() == {"updated": 2, "unchanged": 0, "missing": [theirs, "ses_nope"]}
    assert "priority" not in await stored(world, theirs)  # another organisation's row is not touched
    # One event for each field of each session that really changed, marked as part of a bulk change.
    metas = [e["meta"] for e in await events(world, ids[2])]
    assert sorted(m["to"] for m in metas) == ["low", "resolved"] and all(m["bulk"] for m in metas)


async def test_a_bulk_change_with_an_unknown_assignee_changes_nothing(
    client: httpx.AsyncClient, world: World
):
    ids = list(world.a.session_ids)
    answer = await bulk(
        client, world, {"ids": ids, "triage": "triaged", "assigneeId": world.b.user_id}
    )
    assert_error(answer, 422, "invalid_assignee", field="assigneeId")
    assert all("triage" not in await stored(world, i) for i in ids)  # one transaction: all or none
    assert await world.raw["audit_events"].count_documents({"action": "session.triaged"}) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"ids": [], "triage": "new"},
        {"ids": ["ses_x"] * 101, "triage": "new"},
        {"ids": "ses_x", "triage": "new"},
        {"ids": ["not valid!"], "triage": "new"},
        {"triage": "new"},
    ],
)
async def test_bulk_ids_are_one_to_a_hundred_valid_ids(
    client: httpx.AsyncClient, world: World, body: dict[str, Any]
):
    answer = await bulk(client, world, body)
    assert_error(answer, 422, "invalid_ids", field="ids", allowed={"minItems": 1, "maxItems": 100})


async def test_a_bulk_change_needs_something_to_change_and_a_member(
    client: httpx.AsyncClient, world: World
):
    assert_error(await bulk(client, world, {"ids": list(world.a.session_ids)}), 422, "invalid")
    viewer = await add_member(world.raw, world.a, "viewer")
    refused = await bulk(client, world, {"ids": list(world.a.session_ids), "triage": "new"}, viewer.token)
    assert_error(refused, 403, "forbidden")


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
        {"triage": "resolved", "project": "prj_alpha_2"},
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
    assert 0 < len(want) < 64  # the case is a real narrowing, not everything or nothing
    # Seven a page, so every filter crosses page boundaries, in either order.
    assert await found(client, world, **filters) == want
    assert (await listing(client, world, limit=7, **filters))["total"] == len(want)


async def test_a_row_without_the_fields_is_new_and_nobody_has_it(
    client: httpx.AsyncClient, world: World
):
    await seed_triaged(world)
    bare = {
        r["_id"]
        for r in await world.raw["sessions"].find({"triage": {"$exists": False}}).to_list(None)
    }
    assert bare  # rows from before triage are in the data
    new = {s["id"] for s in (await listing(client, world, triage="new", limit=200))["sessions"]}
    assert bare & {r["_id"] for r in await world.raw["sessions"].find({"org_id": world.a.org_id}).to_list(None)} <= new
    nobody = {s["id"] for s in (await listing(client, world, assignee="none", limit=200))["sessions"]}
    assert {
        r["_id"]
        for r in await world.raw["sessions"].find({"assignee_id": {"$exists": False}}).to_list(None)
        if r["org_id"] == world.a.org_id
    } <= nobody


async def test_a_bad_filter_is_refused_and_another_organisation_is_not_in_the_answer(
    client: httpx.AsyncClient, world: World
):
    headers = bearer(world.a.token)
    answer = await client.get(url(world), params={"assignee": "not valid!"}, headers=headers)
    assert_error(answer, 422, "invalid_assignee", field="assignee")
    for params in ({"triage": "done"}, {"priority": "p1"}):
        assert_error(await client.get(url(world), params=params, headers=headers), 422, "invalid")
    # Bravo's owner is bravo's assignee, never alpha's: the filter is inside alpha's scope.
    other = await listing(client, world, assignee=world.b.user_id, limit=50)
    assert other["sessions"] == [] and other["total"] == 0


async def test_the_triage_fields_can_be_asked_for_by_name_and_are_in_the_lean_view(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    await patch(client, world, sid, {"triage": "triaged", "priority": "high"})
    row = (await listing(client, world, view="summary", triage="triaged"))["sessions"]
    assert [r["id"] for r in row] == [sid]
    assert (row[0]["triage"], row[0]["assigneeId"], row[0]["priority"]) == ("triaged", None, "high")
    only = (await listing(client, world, fields="triage,priority", triage="triaged"))["sessions"]
    assert only == [{"id": sid, "triage": "triaged", "priority": "high"}]


# --- the tabs' counts -------------------------------------------------------------------------------


async def counts(client: httpx.AsyncClient, world: World, token: str | None = None) -> dict[str, Any]:
    answer = await client.get(url(world, "/counts"), headers=bearer(token or world.a.token))
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


async def test_the_counts_are_the_new_sessions_and_the_open_ones_that_are_mine(
    client: httpx.AsyncClient, world: World
):
    await seed_triaged(world)
    new = len(await truth(world, triage="new"))
    mine = len(await truth(world, triage="open", assignee="me"))
    assert 0 < mine < new
    assert await counts(client, world) == {"new": new, "mine": mine, "capped": False}
    # A resolved session that is mine is no longer work; reopening it makes it so again.
    resolved_mine = (await truth(world, triage="resolved", assignee="me"))[0]
    assert (await counts(client, world))["mine"] == mine
    await patch(client, world, resolved_mine, {"triage": "in_progress"})
    assert (await counts(client, world))["mine"] == mine + 1
    # It is the caller's own count: another member has none of these.
    other = await add_member(world.raw, world.a, "member", "second")
    assert (await counts(client, world, other.token))["mine"] == 0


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
    await world.raw["sessions"].insert_many(
        [session_doc(world.b.org_id, world.b.project_id, f"ses_bravo_new_{i}") for i in range(5)]
    )
    assert await counts(client, world, reader) == before
    nothing, _ = await make_token(client, world, "projects:read")
    assert_error(
        await client.get(url(world, "/counts"), headers=bearer(nothing)),
        403,
        "insufficient_scope",
        requiredScope="sessions:read",
    )


# --- an agent ---------------------------------------------------------------------------------------


async def test_an_agent_triages_through_the_mcp_tools_and_the_audit_log_names_its_token(
    client: httpx.AsyncClient, world: World
):
    sid = world.a.session_ids[1]
    secret, token_id = await make_token(client, world, "sessions:write")
    failed, text = await call(client, secret, "update_session", {"session_id": sid, "triage": "triaged"})
    assert not failed and json.loads(text)["triage"] == "triaged"
    failed, text = await call(client, secret, "list_sessions", {"triage": "triaged"})
    assert not failed and [s["id"] for s in json.loads(text)["sessions"]] == [sid]
    failed, text = await call(
        client, secret, "bulk_update_sessions", {"ids": [sid], "priority": "low"}
    )
    assert not failed and json.loads(text)["updated"] == 1
    failed, text = await call(client, secret, "get_session_triage_counts", {})
    assert not failed and set(json.loads(text)) == {"new", "mine", "capped"}
    assert {e["via"]["id"] for e in await events(world, sid)} == {token_id}
    failed, text = await call(client, secret, "update_session", {"session_id": sid, "triage": "done"})
    assert failed and json.loads(text)["error"]["field"] == "triage"


# --- the schema and the indexes ---------------------------------------------------------------------


async def test_the_lists_the_migration_validates_with_are_the_ones_the_application_uses():
    # The migration keeps its own copy: it must never change once applied. A new state needs a new migration.
    assert m0011_triage.TRIAGE == sessions.TRIAGE_STATES
    assert m0011_triage.PRIORITIES == sessions.PRIORITIES


async def test_the_database_itself_refuses_a_bad_triage_value(world: World):
    sid = world.a.session_ids[1]
    for field, value in (("triage", "done"), ("priority", "p1"), ("assignee_id", "not an id!")):
        with pytest.raises(WriteError):
            await world.raw["sessions"].update_one({"_id": sid}, {"$set": {field: value}})
    await world.raw["sessions"].update_one(
        {"_id": sid}, {"$set": {"triage": "resolved", "assignee_id": None, "priority": None}}
    )
    assert (await stored(world, sid))["triage"] == "resolved"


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
    # (the most documents one page may examine, in pages): a filter with its own index reads about a page; one
    # that has none (a missing field is most of the rows) reads the list's own index and drops what does not fit.
    shapes: dict[str, tuple[dict[str, Any], int]] = {
        "new": ({"triage": "new"}, 4),
        "open": ({"triage": "open"}, 6),
        "resolved": ({"triage": "resolved"}, 3),
        "resolved, oldest first": ({"triage": "resolved", "order": "asc"}, 3),
        "a project's resolved": ({"triage": "resolved", "project": world.a.project2_id}, 3),
        "mine": ({"assignee": "me"}, 3),
        "someone's": ({"assignee": "usr_alpha_member"}, 3),
        "urgent": ({"priority": "urgent"}, 3),
        "nobody's": ({"assignee": "none"}, 6),
        "no priority": ({"priority": "none"}, 8),
    }
    for label, (params, pages) in shapes.items():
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
        assert plan["executionStats"]["totalDocsExamined"] <= pages * (page + 1), (label, stages)
