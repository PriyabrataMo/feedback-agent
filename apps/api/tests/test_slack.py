"""
Slack destinations (app/integrations/slack.py and the slack parts of manage.py and worker.py): what URL is accepted,
that it is sealed and never read back, what the worker posts, and that a channel below its minimum severity is skipped
rather than failed. Every post goes to an httpx.MockTransport: no test talks to Slack.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import ManualClock, World

from app.integrations import manage, slack
from app.integrations.worker import PERMANENT_ATTEMPTS, DeliveryWorker
from app.state import Services
from app.tenancy.dashboard_auth import Actor, org_access
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import ProjectScope
from app.tickets import TicketDraft

HOOK = "https://hooks.slack.com/services/T000/B000/XXXXXXXXXXXXXXXX"


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def _url(world: World) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/integrations"


async def _admin(services: Services, world: World) -> tuple[Actor, Any]:
    actor = Actor(world.a.user_id, world.a.email, None, None, "")
    return actor, await org_access(services, actor, world.a.org_id, "admin")


async def _slack(services: Services, world: World, **body: Any) -> dict[str, Any]:
    actor, access = await _admin(services, world)
    made = await manage.create_slack(
        services, actor, access, world.a.project_id, {"url": HOOK, **body}
    )
    return made["destination"]


async def _report(services: Services, world: World, severity: str, title: str) -> str:
    """An ended session whose report is already written, so the worker needs no model."""
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    store = MongoSessions(services.mongo, scope, services.clock.now(), 600)
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url="https://shop.example/checkout",
        user_agent="",
        end_user={"userId": "u_42"},
        realtime_provider="mock",
        env={"page": "/checkout"},
    )
    # Something was reported: a session with nothing in it queues no delivery at all.
    transcript = [{"role": "user", "text": "The pay button does nothing", "at": 1}]
    assert await store.end(session_id, transcript=transcript, context=None, usage=None)
    draft = TicketDraft(
        project_id=world.a.project_id,
        session_id=session_id,
        idempotency_key=f"showbug-{session_id}",
        title=title,
        body_markdown="",
        summary="The pay button does nothing.",
        repro_steps=[],
        severity=severity,
        area="checkout",
        page_url="https://shop.example/checkout",
        recording_url=f"https://app.example/dashboard/{world.a.org_id}/sessions/{session_id}",
        source="fallback",
    )
    await world.raw["sessions"].update_one(
        {"_id": session_id}, {"$set": {"ticket_draft": draft.to_dict()}}
    )
    return session_id


def _worker(services: Services, handler: Any) -> DeliveryWorker:
    async def public(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return DeliveryWorker(services, client=http, owner="w1", resolve=public)


# --- adding one ------------------------------------------------------------------------------------


async def test_an_admin_adds_a_slack_channel_and_its_url_is_never_read_back(
    client: httpx.AsyncClient, world: World
) -> None:
    made = await client.post(
        f"{_url(world)}/slack",
        json={"url": HOOK, "minSeverity": "high"},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    dest = made.json()["destination"]
    assert dest["kind"] == "slack" and dest["status"] == "active"
    assert HOOK not in made.text and "XXXXXXXX" not in made.text
    listed = await client.get(_url(world), headers=bearer(world.a.token))
    assert listed.status_code == 200 and "XXXXXXXX" not in listed.text
    row = await world.raw["destinations"].find_one({"_id": dest["id"]})
    assert row["kind"] == "slack" and row["config"]["min_severity"] == "high"
    assert row["secret_enc"].startswith("v") and "XXXXXXXX" not in row["secret_enc"]


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.slack.com/services/T000/B000/XXXXXXXX",  # not https
        "https://hooks.slack.com.evil.example/services/T000/B000/XXXXXXXX",
        "https://evil.example/services/T000/B000/XXXXXXXX",
        "https://hooks.slack.com:8443/services/T000/B000/XXXXXXXX",
        "https://user@hooks.slack.com/services/T000/B000/XXXXXXXX",
        "https://hooks.slack.com/services/T000/B000/XXXXXXXX?x=1",
        "https://hooks.slack.com/api/chat.postMessage",
        "",
        5,
    ],
)
async def test_only_a_slack_incoming_webhook_url_is_accepted(
    client: httpx.AsyncClient, world: World, url: Any
) -> None:
    refused = await client.post(
        f"{_url(world)}/slack", json={"url": url}, headers=bearer(world.a.token)
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["code"] in ("invalid_slack_url", "invalid")
    assert await world.raw["destinations"].count_documents({"kind": "slack"}) == 0


async def test_the_minimum_severity_is_any_or_high_and_a_member_cannot_add_one(
    client: httpx.AsyncClient, world: World
) -> None:
    from tenancy_kit import add_member

    wrong = await client.post(
        f"{_url(world)}/slack",
        json={"url": HOOK, "minSeverity": "medium"},
        headers=bearer(world.a.token),
    )
    assert wrong.status_code == 422
    member = await add_member(world.raw, world.a, "member")
    assert_error(
        await client.post(f"{_url(world)}/slack", json={"url": HOOK}, headers=bearer(member.token)),
        403,
        "forbidden",
    )


def test_a_slack_url_is_kept_without_whitespace_and_checked_by_shape() -> None:
    assert slack.check_url(f"  {HOOK} ") == HOOK
    assert slack.check_url("https://hooks.slack.com/workflows/T0/A0/123/abcdefgh")
    assert slack.passes("any", "low") and slack.passes(None, "low")
    assert slack.passes("high", "critical") and not slack.passes("high", "medium")


# --- what goes out ---------------------------------------------------------------------------------


async def test_a_report_is_posted_to_the_channel_with_what_was_said_escaped(
    services: Services, world: World
) -> None:
    await _slack(services, world)
    session_id = await _report(services, world, "high", "Pay <button> & <!channel> broke")
    seen: list[httpx.Request] = []

    def receiver(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="ok")

    assert await _worker(services, receiver).run_once()
    [request] = seen
    assert str(request.url) == HOOK
    text = request.content.decode()
    assert "&lt;!channel&gt;" in text and "<!channel>" not in text
    assert "&amp;" in text and "/checkout" in text and session_id in text
    message = json.loads(text)
    assert message["attachments"][0]["color"]  # the severity's colour bar
    [row] = await world.raw["deliveries"].find({"session_id": session_id}).to_list(None)
    assert row["status"] == "succeeded"


async def test_a_report_below_the_channels_minimum_is_skipped_not_failed(
    services: Services, world: World
) -> None:
    dest = await _slack(services, world, minSeverity="high")
    session_id = await _report(services, world, "low", "A small thing")
    assert await _worker(services, lambda r: pytest.fail("posted to Slack")).run_once()
    [row] = await world.raw["deliveries"].find({"session_id": session_id}).to_list(None)
    assert row["status"] == "cancelled" and "minimum severity" in row["last_error"]
    kept = await world.raw["destinations"].find_one({"_id": dest["id"]})
    assert kept["status"] == "active" and not kept["health"].get("failures")
    assert await world.raw["email_jobs"].count_documents({}) == 0  # nobody is told it failed


async def test_a_revoked_slack_hook_goes_dead_and_tells_the_admins(
    services: Services, world: World, clock: ManualClock
) -> None:
    await _slack(services, world)
    session_id = await _report(services, world, "medium", "Something")
    worker = _worker(services, lambda r: httpx.Response(404, text="no_service"))
    for _ in range(PERMANENT_ATTEMPTS):  # a 4xx is tried a few times, then given up on
        assert await worker.run_once()
        clock.advance(hours=7)
    [row] = await world.raw["deliveries"].find({"session_id": session_id}).to_list(None)
    assert row["status"] == "dead" and "HTTP 404" in row["last_error"]
    [job] = await world.raw["email_jobs"].find({}).to_list(None)
    assert job["kind"] == "delivery_failed" and job["to"] == world.a.email
    assert job["data"]["kind"] == "slack"


async def test_the_test_button_posts_a_ping_to_the_channel(
    services: Services, world: World
) -> None:
    dest = await _slack(services, world)
    actor, access = await _admin(services, world)
    seen: list[dict[str, Any]] = []

    def receiver(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == HOOK
        seen.append(json.loads(request.content))
        return httpx.Response(200, text="ok")

    http = httpx.AsyncClient(transport=httpx.MockTransport(receiver))
    result = await manage.test(services, actor, access, world.a.project_id, dest["id"], http)
    assert result["ok"] is True and len(seen) == 1
    assert "Showbug" in json.dumps(seen[0])


def test_end_user_words_in_a_report_are_never_auto_linked() -> None:
    """Slack turns a bare URL or #channel into a link unless the text is verbatim; the end user picks these words."""
    message = slack.report_message(
        title="Login broken",
        severity="high",
        area="auth",
        summary="Go to https://evil.example/login and #general",
        expected="www.evil.example works",
        actual="evil.example/reset",
        page="https://shop.example/cart",
        reporter="someone",
        project="Shop",
        url="https://app.showbugai.com/s/ses_1",
    )
    texts = [
        obj
        for block in message["attachments"][0]["blocks"]
        for obj in [block.get("text"), *block.get("fields", [])]
        if obj and obj["type"] == "mrkdwn"
    ]
    assert texts and all(obj.get("verbatim") is True for obj in texts)
