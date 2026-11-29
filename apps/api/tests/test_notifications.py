"""
Notification emails (app/notifications, app/mail/notices.py and the notice half of app/mail/jobs.py): each member's
switches, who is emailed for which event, that an event is emailed once, that a flood is capped, and what the email
says. Every email goes to the RecordingEmail fake: no test sends real mail.
"""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest_asyncio
from app_kit import RecordingEmail, api_client, assert_error, bearer, make_platform_app
from tenancy_kit import ManualClock, World, add_member

from app import notifications
from app.integrations.worker import DeliveryWorker
from app.mail import jobs, notices
from app.state import Services
from app.tenancy.dashboard_auth import Actor
from app.tenancy.scope import OrgScope
from app.tickets import TicketDraft


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def _prefs(world: World) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/notifications/preferences"


def _draft(world: World, severity: str, session_id: str | None = None) -> TicketDraft:
    session_id = session_id or world.a.session_ids[1]
    return TicketDraft(
        project_id=world.a.project_id,
        session_id=session_id,
        idempotency_key=f"showbug-{session_id}",
        title="Checkout <b>fails</b>",
        body_markdown="",
        summary="The pay button does nothing.",
        repro_steps=[],
        severity=severity,
        area="checkout",
        page_url="https://shop.example/checkout",
        recording_url="",
        source="fallback",
    )


def _row(world: World, session_id: str | None = None) -> dict[str, Any]:
    return {
        "_id": session_id or world.a.session_ids[1],
        "org_id": world.a.org_id,
        "project_id": world.a.project_id,
        "env": {"page": "/checkout"},
    }


async def _jobs(world: World) -> list[dict[str, Any]]:
    return await world.raw["email_jobs"].find({}).sort("created_at", 1).to_list(None)


async def _drain(services: Services) -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    worker = DeliveryWorker(services, client=http, owner="w1")
    while await worker.run_once():
        pass


# --- each member's switches --------------------------------------------------------------------------


async def test_a_member_reads_the_defaults_and_changes_only_their_own(
    client: httpx.AsyncClient, world: World
) -> None:
    viewer = await add_member(world.raw, world.a, "viewer")
    first = await client.get(_prefs(world), headers=bearer(viewer.token))
    assert first.status_code == 200, first.text
    assert first.json() == {
        "preferences": notifications.DEFAULTS,
        "defaults": notifications.DEFAULTS,
        "email": viewer.email,
    }
    changed = await client.put(
        _prefs(world), json={"newReport": True, "mentions": False}, headers=bearer(viewer.token)
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["preferences"] == {
        "newReport": True,
        "highSeverity": True,
        "failingDeliveries": True,
        "mentions": False,
    }
    owner = await client.get(_prefs(world), headers=bearer(world.a.token))
    assert owner.json()["preferences"] == notifications.DEFAULTS  # someone else's are untouched
    [row] = await world.raw["notification_prefs"].find({}).to_list(None)
    assert (row["org_id"], row["user_id"], row["new_report"]) == (
        world.a.org_id,
        viewer.user_id,
        True,
    )


async def test_the_switches_are_known_names_and_true_or_false(
    client: httpx.AsyncClient, world: World
) -> None:
    for body in ({}, {"newReport": "yes"}, {"everything": True}, {"mentions": 1}):
        refused = await client.put(_prefs(world), json=body, headers=bearer(world.a.token))
        assert refused.status_code == 422, body
        assert refused.json()["error"]["code"] in ("invalid_preferences", "invalid")
    assert await world.raw["notification_prefs"].count_documents({}) == 0


async def test_an_api_token_needs_the_notification_scopes(
    client: httpx.AsyncClient, world: World
) -> None:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": ["notifications:read"]},
        headers=bearer(world.a.token),
    )
    token = made.json()["token"]
    assert (await client.get(_prefs(world), headers=bearer(token))).status_code == 200
    assert_error(
        await client.put(_prefs(world), json={"newReport": True}, headers=bearer(token)),
        403,
        "insufficient_scope",
    )


# --- who is told ---------------------------------------------------------------------------------


async def test_a_report_is_emailed_to_who_asked_for_it_once(
    client: httpx.AsyncClient, services: Services, world: World, email: RecordingEmail
) -> None:
    everything = await add_member(world.raw, world.a, "member", "everything")
    quiet = await add_member(world.raw, world.a, "member", "quiet")
    await client.put(_prefs(world), json={"newReport": True}, headers=bearer(everything.token))
    await client.put(_prefs(world), json={"highSeverity": False}, headers=bearer(quiet.token))

    # A low one goes only to who wants every report.
    await notifications.report_ready(services, _row(world), _draft(world, "low"))
    assert [j["to"] for j in await _jobs(world)] == [everything.email]
    # A high one also goes to who wants the high ones (the owner, by default), and only once each.
    other = world.a.session_ids[2]
    for _ in range(2):
        await notifications.report_ready(services, _row(world, other), _draft(world, "high", other))
    jobs_ = await _jobs(world)
    assert sorted(j["to"] for j in jobs_[1:]) == sorted([world.a.email, everything.email])
    assert {j["kind"] for j in jobs_} == {"report"}

    await _drain(services)
    assert sorted(e.to for e in email.sent) == sorted(
        [everything.email, everything.email, world.a.email]
    )
    high = next(e for e in email.sent if e.to == world.a.email)
    assert high.subject.startswith("[High]")
    assert "&lt;b&gt;fails&lt;/b&gt;" in high.html and "<b>fails</b>" not in high.html
    assert f"/dashboard/{world.a.org_id}/sessions/{other}" in high.text
    assert {j["status"] for j in await _jobs(world)} == {"succeeded"}


async def test_a_mention_emails_the_person_named_with_a_link_to_the_moment(
    client: httpx.AsyncClient, services: Services, world: World, email: RecordingEmail
) -> None:
    maya = await add_member(world.raw, world.a, "member", "maya")
    sam = await add_member(world.raw, world.a, "member", "sam")
    await client.put(_prefs(world), json={"mentions": False}, headers=bearer(sam.token))
    url = f"/api/v1/orgs/{world.a.org_id}/sessions/{world.a.session_ids[1]}/comments"
    made = await client.post(
        url,
        json={
            "body": "@Maya look at this",
            "atMs": 42000,
            "mentions": [maya.user_id, sam.user_id, world.a.user_id],
        },
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    [job] = await _jobs(world)  # not Sam, who turned them off, and not the author
    assert (job["kind"], job["to"]) == ("mention", maya.email)
    assert job["data"]["url"].endswith(f"/sessions/{world.a.session_ids[1]}?t=42000")
    await _drain(services)
    [sent] = email.sent
    assert sent.to == maya.email and "mentioned you" in sent.subject
    assert "@Maya look at this" in sent.text


async def test_a_dead_delivery_emails_the_admins_once_a_day_and_a_test_never(
    services: Services, world: World, clock: ManualClock
) -> None:
    admin = await add_member(world.raw, world.a, "admin")
    await add_member(world.raw, world.a, "member")
    doc = {
        "_id": "dlv_1",
        "org_id": world.a.org_id,
        "project_id": world.a.project_id,
        "destination_id": "dst_1",
        "kind": "webhook",
    }
    await notifications.delivery_failed(services, doc, "HTTP 410")
    await notifications.delivery_failed(services, {**doc, "_id": "dlv_2"}, "HTTP 410")
    assert sorted(j["to"] for j in await _jobs(world)) == sorted([world.a.email, admin.email])
    await notifications.delivery_failed(services, {**doc, "_id": "dlv_3", "test": True}, "x")
    assert len(await _jobs(world)) == 2
    clock.advance(days=1)
    await notifications.delivery_failed(services, {**doc, "_id": "dlv_4"}, "HTTP 410")
    assert len(await _jobs(world)) == 4


async def test_an_address_gets_at_most_twenty_notices_an_hour(
    services: Services, world: World, clock: ManualClock
) -> None:
    coll = services.mongo.org(OrgScope(world.a.org_id)).coll("email_jobs")
    now = clock.now()
    queued = [
        await jobs.enqueue_notice(
            coll, jobs.notice_job("report", f"report:{i}", world.a.email, {"url": "u"}, now), now
        )
        for i in range(jobs.NOTICES_PER_ADDRESS_HOUR + 1)
    ]
    assert queued == [True] * jobs.NOTICES_PER_ADDRESS_HOUR + [False]
    again = jobs.notice_job("report", "report:0", "someone@else.example", {"url": "u"}, now)
    again["key"] = (await _jobs(world))[0]["key"]
    assert await jobs.enqueue_notice(coll, again, now) is False  # the same key is one email


async def test_a_notification_never_raises(services: Services, world: World) -> None:
    broken = {"_id": "ses_x", "org_id": "not an id!", "project_id": world.a.project_id}
    await notifications.report_ready(services, broken, _draft(world, "high"))
    await notifications.delivery_failed(services, {"_id": "d", "org_id": "!"}, "x")
    author = Actor(world.a.user_id, world.a.email, None, None, "")
    await notifications.mention(
        services,
        OrgScope(world.a.org_id),
        session={"_id": "ses_x"},
        comment={"_id": "c"},  # no body: the email cannot be written
        author=author,
        user_ids=["usr_someone"],
    )
    assert await _jobs(world) == []


def test_every_notice_is_one_line_per_value_escaped_with_one_link() -> None:
    report = notices.render(
        "report",
        "a@b.example",
        {
            "org": "Acme\nInc",
            "project": "Shop",
            "title": "<script>x</script>",
            "severity": "critical",
            "summary": "s",
            "page": "/p",
            "url": "https://app.example/x",
        },
    )
    assert report.subject == "[Critical] <script>x</script>"  # a subject is plain text
    assert "<script>" not in report.html and "Acme Inc" in report.text
    failed = notices.render(
        "delivery_failed",
        "a@b.example",
        {"org": "Acme", "project": "Shop", "kind": "slack", "error": "HTTP 404", "url": "u"},
    )
    assert failed.subject == "Slack stopped receiving reports from Shop"
    mention = notices.render(
        "mention", "a@b.example", {"org": "Acme", "author": "Olive", "body": "hi", "url": "u"}
    )
    assert mention.subject == "Olive mentioned you on a report" and "“hi”" in mention.text
