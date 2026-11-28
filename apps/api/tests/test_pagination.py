"""
Cursor pagination on the lists that grow (sessions, audit log, deliveries). A page boundary must never skip or
repeat a row, even when many rows share a timestamp; a cursor is only a position inside the caller's own rows;
and a malformed cursor or limit is refused with a code, not a 500.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import NOW, World, audit_doc, session_doc

from app import pagination
from app.state import Services
from app.tenancy.errors import Invalid


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


# --- the cursor itself ------------------------------------------------------------------------------


def test_a_cursor_round_trips_and_is_url_safe():
    at = datetime(2040, 1, 15, 12, 0, 0, 123000, tzinfo=UTC)
    cursor = pagination.encode(at, "ses_abc")
    assert cursor.isascii() and "=" not in cursor and "+" not in cursor and "/" not in cursor
    page = pagination.parse(5, cursor, default=10)
    assert page.limit == 5 and page.after == (at, "ses_abc")
    assert pagination.parse(None, None, default=10).limit == 10
    assert pagination.parse(None, "", default=10).after is None


@pytest.mark.parametrize(
    "cursor",
    [
        "not base64 !!",
        "bm90IGpzb24",  # base64 of "not json"
        "WzFd",  # [1]
        "WyJ4IiwgInkiXQ",  # ["x", "y"]: not a date
        "WyIyMDQwLTAxLTE1VDEyOjAwOjAwIiwgInNlcyJd",  # a date with no timezone
        "WyIyMDQwLTAxLTE1VDEyOjAwOjAwWiIsICJhL2IiXQ",  # an id with a slash
        "WyIyMDQwLTAxLTE1VDEyOjAwOjAwWiIsIDVd",  # a numeric id
        "x" * 201,
    ],
)
def test_a_malformed_cursor_is_invalid(cursor: str):
    with pytest.raises(Invalid) as caught:
        pagination.parse(None, cursor, default=10)
    assert caught.value.code == "invalid_cursor"


def test_window_cuts_the_extra_row_and_names_where_the_next_page_starts():
    rows = [{"_id": f"r{n}", "at": NOW - timedelta(minutes=n)} for n in range(4)]
    page = pagination.Page(3)
    kept, cursor = pagination.window(rows, page, "at")
    assert [r["_id"] for r in kept] == ["r0", "r1", "r2"]
    assert pagination.parse(3, cursor, default=3).after == (NOW - timedelta(minutes=2), "r2")
    assert pagination.window(rows[:3], page, "at") == (rows[:3], None)
    assert pagination.window([], page, "at") == ([], None)


# --- sessions ---------------------------------------------------------------------------------------


async def walk(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    key: str,
    limit: int,
    **filters: str,
) -> list[list[dict[str, Any]]]:
    """Every page of a list, following `nextCursor` until it is null."""
    pages: list[list[dict[str, Any]]] = []
    cursor: str | None = None
    for _ in range(50):
        params: dict[str, Any] = {
            **filters,
            "limit": limit,
            **({"cursor": cursor} if cursor else {}),
        }
        response = await client.get(url, params=params, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        pages.append(body[key])
        cursor = body["nextCursor"]
        if cursor is None:
            return pages
    raise AssertionError("the cursor never ran out")


async def seed_sessions(world: World) -> None:
    stamps = [0, 0, 0, 5, 5, 10, 20]  # minutes ago: several share a timestamp
    await world.raw["sessions"].insert_many(
        [
            session_doc(
                world.a.org_id,
                world.a.project_id,
                f"ses_page_{n:02d}",
                started_at=NOW - timedelta(minutes=minutes),
                status="ended",
                ended_at=NOW,
            )
            for n, minutes in enumerate(stamps)
        ]
    )


async def test_sessions_page_in_order_with_no_gaps_or_repeats(
    client: httpx.AsyncClient, world: World
):
    await seed_sessions(world)
    rows = await world.raw["sessions"].find({"org_id": world.a.org_id}).to_list(None)
    expected = [
        r["_id"] for r in sorted(rows, key=lambda r: (r["started_at"], r["_id"]), reverse=True)
    ]
    assert len(expected) == 11
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    pages = await walk(client, url, bearer(world.a.token), "sessions", 4)
    assert [len(p) for p in pages] == [4, 4, 3]
    assert [s["id"] for page in pages for s in page] == expected
    one_big = await walk(client, url, bearer(world.a.token), "sessions", 200)
    assert len(one_big) == 1 and [s["id"] for s in one_big[0]] == expected


async def test_a_page_that_ends_exactly_on_the_last_row_has_no_next_cursor(
    client: httpx.AsyncClient, world: World
):
    await seed_sessions(world)  # 11 rows
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    exact = await client.get(url, params={"limit": 11}, headers=bearer(world.a.token))
    assert len(exact.json()["sessions"]) == 11 and exact.json()["nextCursor"] is None
    short = await client.get(url, params={"limit": 10}, headers=bearer(world.a.token))
    assert short.json()["nextCursor"] is not None


async def test_the_default_page_is_still_the_dashboards_two_hundred(
    client: httpx.AsyncClient, world: World
):
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    response = await client.get(url, headers=bearer(world.a.token))
    body = response.json()
    assert len(body["sessions"]) == 4 and body["nextCursor"] is None
    assert set(body) == {"sessions", "nextCursor", "total", "totalCapped"}
    assert body["total"] == 4 and body["totalCapped"] is False


@pytest.mark.parametrize("limit", ["0", "-1", "201", "abc", "1.5", ""])
async def test_a_bad_limit_is_refused(client: httpx.AsyncClient, world: World, limit: str):
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    response = await client.get(url, params={"limit": limit}, headers=bearer(world.a.token))
    if limit == "":
        assert response.status_code == 422  # an empty value is not a number either
    assert_error(response, 422, "invalid")


async def test_a_bad_cursor_is_refused_with_its_own_code(client: httpx.AsyncClient, world: World):
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    response = await client.get(url, params={"cursor": "garbage"}, headers=bearer(world.a.token))
    assert_error(response, 422, "invalid_cursor")


async def test_a_cursor_is_a_position_not_a_door_into_another_org(
    client: httpx.AsyncClient, world: World
):
    await seed_sessions(world)
    mine = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/sessions",
        params={"limit": 2},
        headers=bearer(world.a.token),
    )
    cursor = mine.json()["nextCursor"]
    theirs = await client.get(
        f"/api/v1/orgs/{world.b.org_id}/sessions",
        params={"cursor": cursor, "limit": 200},
        headers=bearer(world.b.token),
    )
    assert theirs.status_code == 200
    ids = {s["id"] for s in theirs.json()["sessions"]}
    assert ids and all(i.startswith("ses_bravo") for i in ids)  # only bravo's own rows
    refused = await client.get(
        f"/api/v1/orgs/{world.b.org_id}/sessions",
        params={"cursor": cursor},
        headers=bearer(world.a.token),
    )
    assert_error(refused, 404, "not_found")


@pytest.mark.parametrize(
    ("status", "expected"),
    [("active", {"ses_alpha_0", "ses_alpha_p2"}), ("ended", {"ses_alpha_1", "ses_alpha_2"})],
)
async def test_sessions_filter_by_status(
    client: httpx.AsyncClient, world: World, status: str, expected: set[str]
):
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    response = await client.get(url, params={"status": status}, headers=bearer(world.a.token))
    assert {s["id"] for s in response.json()["sessions"]} == expected


async def test_a_cancelled_session_counts_as_abandoned(client: httpx.AsyncClient, world: World):
    await world.raw["sessions"].insert_many(
        [
            session_doc(world.a.org_id, world.a.project_id, "ses_gone_1", status="cancelled"),
            session_doc(world.a.org_id, world.a.project_id, "ses_gone_2", status="abandoned"),
        ]
    )
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    abandoned = await client.get(url, params={"status": "abandoned"}, headers=bearer(world.a.token))
    assert {s["id"] for s in abandoned.json()["sessions"]} == {"ses_gone_1", "ses_gone_2"}
    assert {s["status"] for s in abandoned.json()["sessions"]} == {"abandoned"}
    assert_error(
        await client.get(url, params={"status": "cancelled"}, headers=bearer(world.a.token)),
        422,
        "invalid",
    )


async def test_the_project_filter_composes_with_paging(client: httpx.AsyncClient, world: World):
    await seed_sessions(world)
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    pages = await walk(client, url, bearer(world.a.token), "sessions", 3)
    flat = [s for page in pages for s in page]
    only_one = await walk(
        client, url, bearer(world.a.token), "sessions", 3, project=world.a.project2_id
    )
    assert [s["id"] for page in only_one for s in page] == [world.a.session2_id]
    assert len(flat) == 11
    refused = await client.get(
        url, params={"project": world.b.project_id}, headers=bearer(world.a.token)
    )
    assert_error(refused, 422, "invalid_project")


# --- the audit log -----------------------------------------------------------------------------------


async def test_the_audit_log_pages_newest_first(client: httpx.AsyncClient, world: World):
    await world.raw["audit_events"].insert_many(
        [
            audit_doc(world.a.org_id, "project.updated", at=NOW - timedelta(seconds=n // 3))
            for n in range(25)
        ]
    )
    rows = await world.raw["audit_events"].find({"org_id": world.a.org_id}).to_list(None)
    expected = [r["_id"] for r in sorted(rows, key=lambda r: (r["at"], r["_id"]), reverse=True)]
    url = f"/api/v1/orgs/{world.a.org_id}/audit"
    pages = await walk(client, url, bearer(world.a.token), "events", 10)
    assert [len(p) for p in pages] == [10, 10, 7]
    assert [e["id"] for page in pages for e in page] == expected
    first = await client.get(url, headers=bearer(world.a.token))
    assert len(first.json()["events"]) == 27 and first.json()["nextCursor"] is None


# --- deliveries --------------------------------------------------------------------------------------


def delivery(world: World, n: int, *, status: str = "dead", minutes: int = 0) -> dict[str, Any]:
    created = NOW - timedelta(minutes=minutes)
    return {
        "_id": f"dlv_{n:04d}",
        "org_id": world.a.org_id,
        "project_id": world.a.project_id,
        "session_id": world.a.session_ids[0],
        "destination_id": "dst_hook",
        "kind": "webhook",
        "event": "session.completed",
        "event_id": f"evt_{n:04d}",
        "key": f"hook:{n}",
        "status": status,
        "attempts": 3,
        "max_attempts": 3,
        "next_attempt_at": created,
        "created_at": created,
    }


async def test_deliveries_page_and_filter(client: httpx.AsyncClient, world: World):
    await world.raw["deliveries"].insert_many(
        [
            delivery(world, n, status="dead" if n % 2 else "succeeded", minutes=n // 2)
            for n in range(9)
        ]
    )
    url = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/integrations/deliveries"
    rows = await world.raw["deliveries"].find({}).to_list(None)
    expected = [
        r["_id"] for r in sorted(rows, key=lambda r: (r["created_at"], r["_id"]), reverse=True)
    ]
    pages = await walk(client, url, bearer(world.a.token), "deliveries", 4)
    assert [len(p) for p in pages] == [4, 4, 1]
    assert [d["id"] for page in pages for d in page] == expected
    dead = await walk(client, url, bearer(world.a.token), "deliveries", 2, status="dead")
    assert sorted(d["id"] for page in dead for d in page) == [
        "dlv_0001",
        "dlv_0003",
        "dlv_0005",
        "dlv_0007",
    ]
    assert_error(
        await client.get(url, params={"status": "nope"}, headers=bearer(world.a.token)),
        422,
        "invalid",
    )
    by_session = await client.get(
        url, params={"session": "ses_nobody"}, headers=bearer(world.a.token)
    )
    assert by_session.json() == {"deliveries": [], "nextCursor": None}
