"""
Small facts an agent depends on, each found in the agent-platform QA (.audit/agent-qa-report.md): a create and a
read agree on a timestamp, a list can be asked for a summary, a test event is logged as the ping it was, and the
rate limiter can say where it stands without spending a request.
"""

import dataclasses
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import World
from test_delivery_log import _admin, _answering, _log
from test_integrations import _destination, public

from app.integrations import manage
from app.ratelimit import RateLimiter
from app.routes.org_sessions import SESSION_FIELDS, SUMMARY_FIELDS
from app.state import Services, SystemClock


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


# --- timestamps ------------------------------------------------------------------------------------------


def test_the_system_clock_hands_out_whole_milliseconds():
    clock = SystemClock()
    for _ in range(2000):
        now = clock.now()
        assert now.microsecond % 1000 == 0 and now.tzinfo is UTC
    assert abs((clock.now() - datetime.now(UTC)).total_seconds()) < 1


async def test_what_a_create_answers_is_what_a_read_says(services: Services, world: World):
    real = dataclasses.replace(services, clock=SystemClock())
    async with api_client(make_platform_app(real)) as client:
        auth = bearer(world.a.token)
        base = f"/api/v1/orgs/{world.a.org_id}/projects"
        made = (await client.post(base, json={"name": "Clocked"}, headers=auth)).json()
        read = (await client.get(f"{base}/{made['id']}", headers=auth)).json()
    assert made["createdAt"] == read["createdAt"] and made["updatedAt"] == read["updatedAt"]
    assert made["keys"][0]["createdAt"] == read["keys"][0]["createdAt"]


# --- smaller lists ---------------------------------------------------------------------------------------


def sessions_url(world: World) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/sessions"


async def test_a_list_of_sessions_is_full_unless_it_asks_for_less(
    client: httpx.AsyncClient, world: World
):
    full = (await client.get(sessions_url(world), headers=bearer(world.a.token))).json()
    assert full["sessions"] and all(set(row) == set(SESSION_FIELDS) for row in full["sessions"])
    assert "transcript" in SESSION_FIELDS and "prefix" in SESSION_FIELDS
    assert (
        "ticketDraft" not in SESSION_FIELDS and "final" not in SESSION_FIELDS
    )  # internal, never sent


async def test_view_summary_sends_only_the_summary_fields(client: httpx.AsyncClient, world: World):
    full = (await client.get(sessions_url(world), headers=bearer(world.a.token))).json()
    brief = await client.get(
        sessions_url(world), params={"view": "summary"}, headers=bearer(world.a.token)
    )
    body = brief.json()
    assert set(SUMMARY_FIELDS) == {
        "id", "projectId", "status", "title", "severity", "url", "startedAt", "endedAt",
        "ticketStatus", "ticketUrl", "triage", "assigneeId", "priority",
    }  # fmt: skip
    assert [row["id"] for row in body["sessions"]] == [row["id"] for row in full["sessions"]]
    assert all(set(row) == set(SUMMARY_FIELDS) for row in body["sessions"])
    assert len(brief.content) < len(json.dumps(full)) and body["total"] == full["total"]


async def test_fields_name_what_to_send_and_win_over_the_view(
    client: httpx.AsyncClient, world: World
):
    auth = bearer(world.a.token)
    only = (
        await client.get(sessions_url(world), params={"fields": "title,usage"}, headers=auth)
    ).json()
    assert all(set(row) == {"id", "title", "usage"} for row in only["sessions"])
    both = await client.get(
        sessions_url(world), params={"view": "summary", "fields": "transcript"}, headers=auth
    )
    assert all(set(row) == {"id", "transcript"} for row in both.json()["sessions"])
    ids = await client.get(sessions_url(world), params={"fields": "id, id"}, headers=auth)
    assert all(set(row) == {"id"} for row in ids.json()["sessions"])


async def test_an_unknown_or_empty_field_list_lists_the_fields_there_are(
    client: httpx.AsyncClient, world: World
):
    for bad in ("title,nope", "", " , ", "Title"):
        response = await client.get(
            sessions_url(world), params={"fields": bad}, headers=bearer(world.a.token)
        )
        assert_error(response, 422, "invalid_fields", field="fields", allowed=list(SESSION_FIELDS))
    assert_error(
        await client.get(
            sessions_url(world), params={"view": "tiny"}, headers=bearer(world.a.token)
        ),
        422,
        "invalid",
        field="view",
        allowed=["summary", "full"],
    )


async def test_a_trimmed_list_still_pages_filters_and_counts(
    client: httpx.AsyncClient, world: World
):
    auth = bearer(world.a.token)
    first = (
        await client.get(sessions_url(world), params={"view": "summary", "limit": 2}, headers=auth)
    ).json()
    assert len(first["sessions"]) == 2 and first["nextCursor"] and first["total"] == 4
    second = (
        await client.get(
            sessions_url(world),
            params={"view": "summary", "limit": 2, "cursor": first["nextCursor"]},
            headers=auth,
        )
    ).json()
    assert len(second["sessions"]) == 2 and second["nextCursor"] is None and second["total"] is None
    ended = (
        await client.get(
            sessions_url(world), params={"view": "summary", "status": "ended"}, headers=auth
        )
    ).json()
    assert ended["sessions"] and all(row["status"] == "ended" for row in ended["sessions"])


# --- the log of a test -----------------------------------------------------------------------------------


async def test_a_test_event_is_logged_as_the_ping_it_was_about_no_session(
    services: Services, world: World
):
    actor, access = await _admin(services, world)
    hook = await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    await manage.test(
        services, actor, access, world.a.project_id, hook["_id"], _answering(200), resolve=public
    )
    (row,) = await _log(services, world, access)
    assert row["test"] is True and row["event"] == "ping" and row["sessionId"] is None
    assert row["sessionTitle"] is None and row["status"] == "succeeded"


# --- the rate limiter ------------------------------------------------------------------------------------


def test_peeking_reports_the_budget_without_spending_it():
    now = [0.0]
    limiter = RateLimiter(60, monotonic=lambda: now[0])
    assert limiter.peek("k").remaining == 60 and limiter.peek("k").allowed
    for _ in range(60):
        limiter.hit("k")
    drained = limiter.peek("k")
    assert drained.remaining == 0 and not drained.allowed and drained.retry_after == 1
    assert limiter.peek("k") == drained  # looking again changes nothing
    now[0] = 30.0  # refilled at a request a second
    assert limiter.peek("k").remaining == 30
    assert limiter.hit("k").remaining == 29
