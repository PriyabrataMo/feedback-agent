"""
The dashboard's sessions list at scale: text search, a time range, either order, the count of what matches, and
the indexes behind it all. A page boundary must never skip or repeat a row whatever narrows the list, a search is
text and never a pattern, and every way of narrowing reads its rows in index order instead of sorting a pile.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from mongo_spy import CommandSpy
from tenancy_kit import NOW, World, session_doc

from app import pagination
from app.db import MIGRATIONS, Unavailable
from app.db.migrate import apply_pending, is_current
from app.db.scoped import ScopedCollection
from app.routes import org_sessions
from app.state import Services


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def at(minutes: int) -> datetime:
    return NOW - timedelta(minutes=minutes)


async def listing(client: httpx.AsyncClient, world: World, **params: Any) -> dict[str, Any]:
    response = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/sessions", params=params, headers=bearer(world.a.token)
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def found(client: httpx.AsyncClient, world: World, **params: Any) -> list[str]:
    """The ids of every page of the list, at seven a page so that every query crosses page boundaries."""
    ids: list[str] = []
    cursor: str | None = None
    for _ in range(100):
        extra = {"cursor": cursor} if cursor else {}
        body = await listing(client, world, limit=7, **extra, **params)
        ids += [s["id"] for s in body["sessions"]]
        cursor = body["nextCursor"]
        if cursor is None:
            return ids
    raise AssertionError("the cursor never ran out")


async def seed_words(world: World) -> None:
    """Four of alpha's sessions that differ in what a search looks at, and one of bravo's that matches too."""
    a = world.a
    await world.raw["sessions"].insert_many(
        [
            session_doc(
                a.org_id,
                a.project_id,
                "ses_find_1",
                status="ended",
                started_at=at(1),
                url="https://shop.test/checkout",
                summary="Pay button does nothing",
                end_user={"userId": "ann"},
            ),
            session_doc(
                a.org_id,
                a.project_id,
                "ses_find_2",
                status="ended",
                started_at=at(2),
                url="https://shop.test/account",
                end_user={"userId": "Bob.Smith"},
            ),
            session_doc(
                a.org_id,
                a.project2_id,
                "ses_find_3",
                status="abandoned",
                started_at=at(3),
                url="https://blog.test/a+b(c)",
                summary="Search is slow",
                end_user={"userId": "cy"},
            ),
            session_doc(
                a.org_id,
                a.project2_id,
                "ses_find_4",
                status="cancelled",
                started_at=at(4),
                url="https://blog.test/x",
                end_user={"userId": "ann"},
            ),
            session_doc(
                world.b.org_id,
                world.b.project_id,
                "ses_find_other_org",
                url="https://shop.test/checkout",
                summary="Pay button does nothing",
                end_user={"userId": "ann"},
            ),
        ]
    )


# --- search -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("checkout", {"ses_find_1"}),  # the page
        ("SHOP.TEST/ACC", {"ses_find_2"}),  # ignoring case
        ("pay button", {"ses_find_1"}),  # the summary
        ("bob.smith", {"ses_find_2"}),  # who reported it
        ("ann", {"ses_find_1", "ses_find_4"}),
        ("ses_find_3", {"ses_find_3"}),  # the session's own id
        ("  checkout  ", {"ses_find_1"}),  # the ends are trimmed
        ("nothing-here", set()),
    ],
)
async def test_search_finds_a_page_a_summary_a_reporter_or_an_id(
    client: httpx.AsyncClient, world: World, q: str, expected: set[str]
):
    await seed_words(world)
    ids = {s["id"] for s in (await listing(client, world, q=q, limit=200))["sessions"]}
    assert ids == expected  # and never bravo's session, which matches "checkout" too


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("a.c", set()),  # as a pattern this would match "acc" in /account
        (".*", set()),
        ("x|checkout", set()),
        ("a+b(c)", {"ses_find_3"}),  # a pattern would read this as "ab" and an open group
        ("(", {"ses_find_3"}),  # an unbalanced group would be an error
        ("[", set()),
        ("\\", set()),
        ("$", set()),
    ],
)
async def test_a_search_is_text_never_a_pattern(
    client: httpx.AsyncClient, world: World, q: str, expected: set[str]
):
    await seed_words(world)
    ids = {s["id"] for s in (await listing(client, world, q=q, limit=200))["sessions"]}
    assert ids == expected


async def test_a_blank_search_is_no_search_and_hostile_text_is_cleaned_not_refused(
    client: httpx.AsyncClient, world: World
):
    await seed_words(world)
    everything = await found(client, world)
    assert await found(client, world, q="   ") == everything == await found(client, world, q="")
    assert await found(client, world, q="check\x00out") == [
        "ses_find_1"
    ]  # a control character is dropped
    assert await found(client, world, q="\x07\x00") == everything
    assert_error(
        await client.get(
            f"/api/v1/orgs/{world.a.org_id}/sessions",
            params={"q": "x" * 101},
            headers=bearer(world.a.token),
        ),
        422,
        "invalid",
    )
    assert await found(client, world, q="x" * 100) == []


async def test_a_search_never_counts_or_returns_another_organisations_sessions(
    client: httpx.AsyncClient, world: World
):
    await seed_words(world)
    body = await listing(client, world, q="checkout")
    assert [s["id"] for s in body["sessions"]] == ["ses_find_1"] and body["total"] == 1


# --- the other filters, the order and the pages -----------------------------------------------------


async def seed_many(world: World, n: int = 60) -> None:
    a = world.a
    await world.raw["sessions"].insert_many(
        [
            session_doc(
                a.org_id,
                (a.project_id, a.project2_id)[i % 2],
                f"ses_many_{i:03d}",
                status=("ended", "ended", "abandoned", "cancelled", "active")[i % 5],
                started_at=at(i // 3),  # three at a time share a timestamp
                url=f"https://shop.test/{'cart' if i % 3 == 0 else 'help'}/{i}",
                end_user={"userId": f"user{i % 4}"},
            )
            for i in range(n)
        ]
    )


async def expected(
    world: World,
    *,
    q: str | None = None,
    status: str | None = None,
    project: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[str]:
    """The answer worked out from the stored rows with plain Python: the ground truth."""
    rows = await world.raw["sessions"].find({"org_id": world.a.org_id}).to_list(None)
    words = (q or "").lower()
    states = {"abandoned": {"abandoned", "cancelled"}}.get(status or "", {status})

    def keep(row: dict[str, Any]) -> bool:
        seen = [
            row["_id"],
            row.get("url"),
            row.get("summary"),
            (row.get("end_user") or {}).get("userId"),
        ]
        return (
            (status is None or row["status"] in states)
            and (project is None or row["project_id"] == project)
            and (start is None or row["started_at"] >= start)
            and (end is None or row["started_at"] < end)
            and (not words or any(words in (value or "").lower() for value in seen))
        )

    kept = [r for r in rows if keep(r)]
    return [r["_id"] for r in sorted(kept, key=lambda r: (r["started_at"], r["_id"]), reverse=True)]


async def test_search_and_every_filter_compose_with_paging_in_both_orders(
    client: httpx.AsyncClient, world: World
):
    await seed_many(world)
    p2 = world.a.project2_id
    cases: list[dict[str, Any]] = [
        {"q": "cart"},
        {"q": "cart", "status": "ended"},
        {"q": "cart", "project": p2},
        {"q": "user1", "start": at(10), "end": at(4)},
        {"status": "abandoned"},  # cancelled counts as abandoned
        {"status": "active", "project": world.a.project_id},
        {"start": at(5)},
        {"end": at(8), "status": "ended"},
        {},
    ]
    for case in cases:
        want = await expected(world, **case)
        assert want or case.get("q") == "cart" and case.get("project") == p2 or case, case
        params: dict[str, Any] = {}
        for key, param in (("q", "q"), ("status", "status"), ("project", "project")):
            if key in case:
                params[param] = case[key]
        if "start" in case:
            params["from"] = case["start"].isoformat()
        if "end" in case:
            params["to"] = case["end"].isoformat()
        assert await found(client, world, **params) == want, case
        assert await found(client, world, order="asc", **params) == want[::-1], case


async def test_the_oldest_first_pages_never_skip_or_repeat_rows_that_share_a_timestamp(
    client: httpx.AsyncClient, world: World
):
    await seed_many(world)
    everything = await expected(world)
    assert len(set(everything)) == len(everything) > 40
    for size in (1, 2, 3, 4, 5, 9):
        ids: list[str] = []
        cursor: str | None = None
        while True:
            extra = {"cursor": cursor} if cursor else {}
            body = await listing(client, world, order="asc", limit=size, **extra)
            ids += [s["id"] for s in body["sessions"]]
            if (cursor := body["nextCursor"]) is None:
                break
        assert ids == everything[::-1], size


async def test_a_cursor_from_one_order_in_the_other_is_still_only_a_position(
    client: httpx.AsyncClient, world: World
):
    await seed_many(world)
    newest = await listing(client, world, limit=5)
    older = await listing(client, world, limit=5, order="asc", cursor=newest["nextCursor"])
    assert all(s["id"] for s in older["sessions"])  # no error, no other organisation's rows
    assert {s["id"] for s in older["sessions"]} <= set(await expected(world))


@pytest.mark.parametrize(
    ("start", "end", "expected_ids"),
    [
        (
            "2040-01-15T11:57:00+00:00",
            None,
            {"ses_find_1", "ses_find_2", "ses_find_3"},
        ),  # from is inclusive
        (None, "2040-01-15T11:57:00+00:00", {"ses_find_4"}),  # to is exclusive
        (
            "2040-01-15T11:57:00",
            "2040-01-15T11:59:00",
            {"ses_find_2", "ses_find_3"},
        ),  # no offset: UTC
        ("2040-01-15T17:27:00+05:30", "2040-01-15T17:29:00+05:30", {"ses_find_2", "ses_find_3"}),
        ("2040-01-16T00:00:00Z", None, set()),
        ("2040-01-15T11:59:00Z", "2040-01-15T11:57:00Z", set()),  # backwards: nothing, not an error
    ],
)
async def test_the_time_range_is_from_inclusive_to_exclusive_in_utc(
    client: httpx.AsyncClient,
    world: World,
    start: str | None,
    end: str | None,
    expected_ids: set[str],
):
    await seed_words(world)
    params = {k: v for k, v in (("from", start), ("to", end)) if v}
    ids = {s["id"] for s in (await listing(client, world, **params, limit=200))["sessions"]}
    assert ids & {"ses_find_1", "ses_find_2", "ses_find_3", "ses_find_4"} == expected_ids


@pytest.mark.parametrize(
    "params", [{"from": "yesterday"}, {"to": "2040-13-45"}, {"order": "sideways"}, {"order": "ASC"}]
)
async def test_a_bad_range_or_order_is_refused(
    client: httpx.AsyncClient, world: World, params: dict[str, str]
):
    response = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/sessions", params=params, headers=bearer(world.a.token)
    )
    assert_error(response, 422, "invalid")


# --- the count --------------------------------------------------------------------------------------


async def test_the_first_page_counts_what_matches_and_later_pages_do_not(
    client: httpx.AsyncClient, world: World
):
    await seed_many(world)
    everything = len(await expected(world))
    first = await listing(client, world, limit=5)
    assert first["total"] == everything > 5 and first["totalCapped"] is False  # not the page's five
    after = await listing(client, world, limit=5, cursor=first["nextCursor"])
    assert after["total"] is None and after["totalCapped"] is None
    carts = len(await expected(world, q="cart", status="ended"))
    narrowed = await listing(client, world, limit=5, q="cart", status="ended")
    assert narrowed["total"] == carts
    empty = await listing(client, world, q="nothing-here")
    assert empty["total"] == 0 and empty["totalCapped"] is False and empty["sessions"] == []


async def test_a_count_stops_at_its_cap_and_says_so(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
):
    await seed_many(world, 12)
    monkeypatch.setattr(org_sessions, "COUNT_CAP", 5)
    capped = await listing(client, world, limit=3)
    assert capped["total"] == 5 and capped["totalCapped"] is True
    monkeypatch.setattr(org_sessions, "COUNT_CAP", 1000)
    assert (await listing(client, world, limit=3))["totalCapped"] is False


async def test_a_count_that_fails_or_drags_leaves_the_rows_alone(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
):
    await seed_many(world, 12)

    async def refused(self: ScopedCollection, *args: Any, **kwargs: Any) -> int:
        raise Unavailable("MongoDB query exceeded its time limit")

    monkeypatch.setattr(ScopedCollection, "count", refused)
    body = await listing(client, world, limit=3)
    assert len(body["sessions"]) == 3 and body["nextCursor"] and body["total"] is None
    assert body["totalCapped"] is None

    async def drags(self: ScopedCollection, *args: Any, **kwargs: Any) -> int:
        await asyncio.sleep(30)
        return 0

    monkeypatch.setattr(ScopedCollection, "count", drags)
    monkeypatch.setattr(org_sessions, "COUNT_SECONDS", 0.05)
    body = await listing(client, world, limit=3)
    assert len(body["sessions"]) == 3 and body["total"] is None


# --- the indexes ------------------------------------------------------------------------------------


def stage_names(plan: Any) -> list[str]:
    if isinstance(plan, dict):
        own = [str(plan["stage"])] if "stage" in plan else []
        return own + [name for value in plan.values() for name in stage_names(value)]
    if isinstance(plan, list):
        return [name for value in plan for name in stage_names(value)]
    return []


async def test_every_way_of_narrowing_the_list_reads_rows_in_index_order(
    client: httpx.AsyncClient, world: World, spy: CommandSpy
):
    """Asks the server how it ran the queries the route really sent: no sort of a pile, no scan of everything."""
    await seed_many(world, 300)
    page = 10
    deep = pagination.encode(at(60), "ses_many_150")
    shapes: dict[str, dict[str, Any]] = {
        "everything": {},
        "a deep page": {"cursor": deep},
        "a deep page, oldest first": {
            "cursor": pagination.encode(at(60), "ses_many_150"),
            "order": "asc",
        },
        "oldest first": {"order": "asc"},
        "one project": {"project": world.a.project2_id},
        "one project, deep": {"project": world.a.project2_id, "cursor": deep},
        "a rare status": {"status": "active"},
        "abandoned and cancelled": {"status": "abandoned"},
        "a project's status": {"project": world.a.project_id, "status": "ended"},
        "a project's status, deep": {
            "project": world.a.project_id,
            "status": "ended",
            "cursor": deep,
        },
        "a time range": {"from": at(40).isoformat()},
        "a range with a status": {
            "from": at(100).isoformat(),
            "to": at(20).isoformat(),
            "status": "ended",
        },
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
        assert examined <= 3 * (page + 1), (label, examined)  # not the whole range up to the page


async def _seed_full_rows(world: World) -> None:
    """Sessions with everything a row can hold: a whole draft, counters, a reporter, a ticket, a cancellation."""
    a = world.a
    draft = {
        "project_id": a.project_id,
        "session_id": "ses_full_1",
        "idempotency_key": "k",
        "title": "Pay does nothing",
        "summary": "S",
        "repro_steps": ["Open the cart"],
        "severity": "high",
        "area": "checkout",
        "frequency": "always",
        "confidence": "medium",
        "expected": "A receipt",
        "actual": "Nothing",
        "missing_info": ["Which card?"],
        "body_markdown": "the whole rendered ticket " * 400,
        "labels": ["bug"],
    }
    await world.raw["sessions"].insert_many(
        [
            session_doc(
                a.org_id,
                a.project_id,
                "ses_full_1",
                status="ended",
                started_at=at(1),
                ended_at=at(0),
                url="https://shop.test/cart",
                user_agent="UA",
                end_user={"userId": "ann", "email": "ann@example.com"},
                realtime_provider="openai",
                transcript=[{"role": "user", "text": "Pay does nothing", "at": 1}],
                context={"console": [{"level": "error", "message": "boom"}]},
                usage={"audio": 10},
                ticket_status="created",
                ticket_url="https://linear.app/acme/issue/ENG-1",
                ticket_external_id="ENG-1",
                ticket_error=None,
                summary="S",
                repro_steps=["Open the cart"],
                ticket_draft=draft,
                event_segments=3,
                media_urls=4,
                realtime_calls=1,
                media_bytes=1000,
                event_bytes=200,
            ),
            session_doc(a.org_id, a.project_id, "ses_full_2", status="ended", started_at=at(2)),
            session_doc(
                a.org_id,
                a.project_id,
                "ses_full_3",
                status="cancelled",
                started_at=at(3),
                cancelled_at=at(2),
            ),  # fmt: skip
            session_doc(a.org_id, a.project_id, "ses_full_4", started_at=at(4)),
        ]
    )


async def test_a_list_row_is_exactly_what_the_whole_session_would_give(
    client: httpx.AsyncClient, world: World
) -> None:
    from app.tenancy.recordings import session_of

    await _seed_full_rows(world)
    body = await listing(client, world)
    rows = await world.raw["sessions"].find({"org_id": world.a.org_id}).to_list(None)
    whole = {r["_id"]: session_of(r).to_api() for r in rows}
    expected = [whole[s["id"]] for s in body["sessions"]]
    assert {f"ses_full_{i}" for i in range(1, 5)} <= {s["id"] for s in body["sessions"]}
    assert json.dumps(body["sessions"]) == json.dumps(json.loads(json.dumps(expected)))


async def test_the_list_reads_only_what_it_shows(
    client: httpx.AsyncClient, world: World, spy: CommandSpy
) -> None:
    await _seed_full_rows(world)
    spy.reset()
    await listing(client, world)
    [sent] = [e for e in spy.events if e.command == "find" and e.collection == "sessions"]
    projection = sent.projection or {}
    assert projection.get("ticket_draft.title") == 1 and "ticket_draft" not in projection
    assert "event_segments" not in projection and "deadline_at" not in projection
    assert all(value == 1 for value in projection.values())  # an inclusion: nothing else comes back


async def test_the_migration_adds_the_list_indexes_and_keeps_the_one_the_old_build_uses(
    world: World,
):
    keys = {
        name: [field for field, _ in info["key"]]
        for name, info in (await world.raw["sessions"].index_information()).items()
    }
    ordered = ["started_at", "_id"]
    assert keys["org_started_id"] == ["org_id", *ordered]
    assert keys["project_started_id"] == ["org_id", "project_id", *ordered]
    assert keys["status_started_id"] == ["org_id", "status", *ordered]
    assert keys["project_status_started_id"] == ["org_id", "project_id", "status", *ordered]
    assert "project_started" in keys  # dropped only once no old build runs


async def test_a_build_from_before_the_migration_runs_fine_against_a_database_that_has_it(
    world: World,
):
    assert any(m.name == "sessions_list" for m in MIGRATIONS)
    # A build that has never heard of this migration (or of any after it).
    old = [m for m in MIGRATIONS if m.version < "0006"]
    # It starts: a migration it does not know is ignored. And it applies nothing and drops nothing.
    assert await is_current(world.raw, old) is True
    assert await apply_pending(world.raw, old) == []
    assert "org_started_id" in await world.raw["sessions"].index_information()
