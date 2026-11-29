"""
The Insights reads (app/insights, app/routes/insights.py, `GET /sessions/facets`): the environment filters of the
sessions list, the facet counts, and the trends, computed from the sessions as they are stored.
"""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import NOW, World, session_doc

from app.state import Services
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import ProjectScope


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def _env(browser: str, page: str, **more: Any) -> dict[str, Any]:
    return {"browser": browser, "os": "macOS", "device": "desktop", "page": page, **more}


async def _report(
    world: World,
    *,
    days_ago: float,
    env: dict[str, Any] | None,
    severity: str | None = None,
    request: str | None = None,
    user: str | None = None,
    project: str | None = None,
) -> str:
    sid = new_id("ses")
    started = NOW - timedelta(days=days_ago)
    await world.raw["sessions"].insert_one(
        session_doc(
            world.a.org_id,
            project or world.a.project_id,
            sid,
            status="ended",
            started_at=started,
            ended_at=started,
            **({"env": env} if env else {}),
            **({"sig": {"request": request, "error": None}} if request else {}),
            **({"end_user": {"userId": user}} if user else {}),
            **({"ticket_draft": {"severity": severity, "title": "t"}} if severity else {}),
        )
    )
    return sid


async def _seed(world: World) -> dict[str, str]:
    return {
        "chrome_checkout": await _report(
            world,
            days_ago=0.1,
            env=_env("Chrome", "/checkout", release="1.4.2"),
            severity="high",
            request="POST /api/orders 500",
            user="u_1",
        ),
        "chrome_cart": await _report(
            world,
            days_ago=1,
            env=_env("Chrome", "/cart", release="1.4.1"),
            severity="low",
            request="POST /api/orders 500",
            user="u_2",
        ),
        "safari": await _report(
            world,
            days_ago=2,
            env=_env("Safari", "/checkout", environment="production"),
            severity="critical",
            user="u_1",
        ),
        "old": await _report(world, days_ago=40, env=_env("Firefox", "/old")),
    }


async def test_the_sessions_list_filters_by_environment_and_shows_it(
    client: httpx.AsyncClient, world: World
) -> None:
    ids = await _seed(world)
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    chrome = await client.get(url, params={"browser": "Chrome"}, headers=bearer(world.a.token))
    assert chrome.status_code == 200, chrome.text
    listed = chrome.json()["sessions"]
    assert [s["id"] for s in listed] == [ids["chrome_checkout"], ids["chrome_cart"]]
    assert listed[0]["env"]["release"] == "1.4.2"
    both = await client.get(
        url, params={"browser": "Chrome", "page": "/checkout"}, headers=bearer(world.a.token)
    )
    assert [s["id"] for s in both.json()["sessions"]] == [ids["chrome_checkout"]]
    user = await client.get(url, params={"user": "u_1"}, headers=bearer(world.a.token))
    assert {s["id"] for s in user.json()["sessions"]} == {ids["chrome_checkout"], ids["safari"]}
    long = await client.get(url, params={"browser": "x" * 201}, headers=bearer(world.a.token))
    assert_error(long, 422, "invalid")


async def test_facets_count_the_values_of_the_range_most_common_first(
    client: httpx.AsyncClient, world: World
) -> None:
    await _seed(world)
    url = f"/api/v1/orgs/{world.a.org_id}/sessions/facets"
    answer = await client.get(url, headers=bearer(world.a.token))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    # Three of these and the tenant's four seeded sessions; the 40-day-old one is out of range.
    assert body["days"] == 30 and body["total"] == 7
    assert body["facets"]["browser"] == [
        {"value": "Chrome", "count": 2},
        {"value": "Safari", "count": 1},
    ]
    assert body["facets"]["page"][0] == {"value": "/checkout", "count": 2}
    assert body["facets"]["user"] == [{"value": "u_1", "count": 2}, {"value": "u_2", "count": 1}]
    assert body["facets"]["account"] == []
    narrowed = await client.get(
        url, params={"browser": "Safari", "days": 90}, headers=bearer(world.a.token)
    )
    assert narrowed.json()["facets"]["environment"] == [{"value": "production", "count": 1}]
    other = await client.get(url, params={"project": "prj_nope"}, headers=bearer(world.a.token))
    assert_error(other, 422, "invalid_project")


async def test_the_stats_are_per_day_by_severity_with_the_top_pages_and_requests(
    client: httpx.AsyncClient, world: World
) -> None:
    await _seed(world)
    answer = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/stats", params={"days": 7}, headers=bearer(world.a.token)
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert len(body["daily"]) == 7 and body["daily"][-1]["date"] == NOW.strftime("%Y-%m-%d")
    today, yesterday, before = body["daily"][-1], body["daily"][-2], body["daily"][-3]
    assert (today["total"], today["high"], today["unknown"]) == (3, 1, 2)  # and two seeded ones
    assert (yesterday["total"], yesterday["low"]) == (1, 1)
    assert (before["total"], before["critical"]) == (1, 1)
    assert body["totals"]["reports"] == 5
    assert body["totals"]["highSeverity"] == 2
    assert body["totals"]["users"] == 2
    # The whole backlog, of any date: the 40-day-old report and the two the tenant was seeded with too.
    assert body["totals"]["untriaged"] == 6
    assert body["topPages"][0] == {"page": "/checkout", "reports": 2}
    assert body["topRequests"] == [{"request": "POST /api/orders 500", "reports": 2}]
    assert body["delivery"] == {"succeeded": 0, "failed": 0, "pending": 0, "problems": []}


async def test_a_token_without_integrations_read_sees_no_delivery_health(
    client: httpx.AsyncClient, world: World
) -> None:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": ["sessions:read"]},
        headers=bearer(world.a.token),
    )
    token = made.json()["token"]
    answer = await client.get(f"/api/v1/orgs/{world.a.org_id}/stats", headers=bearer(token))
    assert answer.status_code == 200 and answer.json()["delivery"] is None
    other = await client.get(f"/api/v1/orgs/{world.b.org_id}/stats", headers=bearer(token))
    assert other.status_code in (401, 403, 404)


async def test_a_session_keeps_its_env_from_the_start_and_its_signature_from_the_end(
    services: Services, world: World
) -> None:
    store = MongoSessions(
        services.mongo, ProjectScope(world.a.org_id, world.a.project_id), NOW, 600
    )
    sid = new_id("ses")
    made = await store.create(
        id=sid,
        url="https://shop.example/cart",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
        env={"browser": "Chrome", "page": "/cart"},
    )
    assert made.env == {"browser": "Chrome", "page": "/cart"}
    sig = {"request": "GET /api/cart 500", "error": None}
    assert await store.end(sid, transcript=[], context=None, usage=None, sig=sig)
    row = await world.raw["sessions"].find_one({"_id": sid})
    assert row["env"]["browser"] == "Chrome" and row["sig"] == sig
