"""
The public no-signup demo (docs/public-demo.md): a project marked `public_demo` has its own daily ceiling outside the
platform's, a few starts per visitor address, short reports, an optional Turnstile check, a public view of a report
that only its own visitor can open, a moderated public issue, and short retention.

The app is the real one over a real replica set; outbound HTTP (Turnstile, moderation, GitHub) is a MockTransport.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from app_kit import ScriptedRealtime, bearer, sdk_headers
from fastapi import FastAPI
from tenancy_kit import NOW, ManualClock, Tenant, World
from test_delivery_worker import _destination, public

from app.integrations.worker import DeliveryWorker
from app.main import create_app
from app.state import Services
from app.tenancy import demo, lifecycle
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import ProjectScope
from app.tenancy.sdk_keys import SdkKeys

ORIGIN = "https://showbugai.com"
VISITOR = "203.0.113.9"
pytestmark = pytest.mark.blocking_data_plane


def build_app(
    services: Services,
    realtime: ScriptedRealtime,
    client: httpx.AsyncClient | None = None,
    **settings: Any,
) -> FastAPI:
    app = create_app(
        replace(services.settings, **settings), realtime=realtime, ticket_client=client
    )
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    return app


@asynccontextmanager
async def caller(app: FastAPI, address: str = VISITOR) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=(address, 4321))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await app.state.reaper.aclose()


async def project(client: httpx.AsyncClient, world: World, tenant: Tenant, *, demo_: bool) -> str:
    """A new project of `tenant` allowing ORIGIN, the public demo or not; its public key."""
    made = await client.post(
        f"/api/v1/orgs/{tenant.org_id}/projects",
        json={"name": "Northwind Billing", "allowedOrigins": [ORIGIN]},
        headers=bearer(tenant.token),
    )
    assert made.status_code == 201, made.text
    if demo_:
        await world.raw["projects"].update_one(
            {"_id": made.json()["id"]}, {"$set": {"public_demo": True}}
        )
    return str(made.json()["keys"][0]["publicKey"])


async def start(client: httpx.AsyncClient, key: str, **body: Any) -> httpx.Response:
    return await client.post("/api/v1/sessions", json=body, headers=sdk_headers(key, origin=ORIGIN))


async def view(
    client: httpx.AsyncClient, key: str, session_id: str, token: object
) -> httpx.Response:
    return await client.post(
        f"/api/v1/demo/sessions/{session_id}",
        json={"token": token},
        headers=sdk_headers(key, origin=ORIGIN),
    )


# --- the visitor's own report ----------------------------------------------------------------------


async def test_the_visitor_sees_their_own_report_redacted_with_the_token_their_start_returned(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    app = build_app(services, realtime)
    async with caller(app) as client:
        key = await project(client, world, world.a, demo_=True)
        started = await start(client, key)
        assert started.status_code == 201, started.text
        session_id, token = started.json()["sessionId"], started.json()["viewToken"]
        assert started.json()["maxSessionSeconds"] == 90  # whatever the project stored

        ended = await client.post(
            f"/api/v1/sessions/{session_id}/end",
            json={
                "transcript": [{"role": "user", "text": "The total is wrong", "at": 1}],
                "context": {
                    "consoleErrors": [{"level": "error", "message": "TypeError: x", "at": 1}],
                    "failedRequests": [
                        {"method": "POST", "url": f"{ORIGIN}/api/pay", "status": 500, "at": 2}
                    ],
                },
            },
            headers=sdk_headers(key, origin=ORIGIN),
        )
        assert ended.status_code == 200
        seen = await view(client, key, session_id, token)

    assert seen.status_code == 200 and seen.headers["access-control-allow-origin"] == ORIGIN
    body = seen.json()
    assert body["status"] == "ended"
    assert body["transcript"] == [{"role": "user", "text": "The total is wrong"}]
    assert body["consoleErrors"] == [{"level": "error", "message": "TypeError: x"}]
    assert body["failedRequests"] == [{"method": "POST", "url": f"{ORIGIN}/api/pay", "status": 500}]
    assert body["issue"] == {"status": "skipped", "url": None, "reason": None}  # nothing connected
    # Nothing that is not built field by field: no recording, no address, no user agent, no ids of ours.
    text = json.dumps(body)
    for leak in (
        "user_agent",
        "userAgent",
        "recording",
        "prefix",
        "ip_hash",
        VISITOR,
        "view_token",
    ):
        assert leak not in text
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["demo"] is True and token not in json.dumps(
        row, default=str
    )  # only its hash is kept


async def test_the_public_view_refuses_a_wrong_token_and_any_session_that_is_not_the_demos(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    app = build_app(services, realtime)
    async with caller(app) as client:
        demo_key = await project(client, world, world.a, demo_=True)
        customer_key = await project(client, world, world.b, demo_=False)
        mine = (await start(client, demo_key)).json()
        theirs = (await start(client, customer_key)).json()
        assert "viewToken" not in theirs  # a customer's session never gets one

        real = mine["viewToken"]
        # One character changed in the middle, to one it is not: always a different token. (Swapping the last
        # character for "A" was the real token 1 time in 16, as base64url's last character has 16 values here.)
        middle = len(real) // 2
        wrong = real[:middle] + ("B" if real[middle] != "B" else "C") + real[middle + 1 :]
        assert wrong != real
        for token in ("", None, "x" * 43, wrong, ["list"]):
            assert (await view(client, demo_key, mine["sessionId"], token)).status_code == 404
        # The demo's token cannot open a customer's session through the demo's key, nor through theirs.
        assert (
            await view(client, demo_key, theirs["sessionId"], mine["viewToken"])
        ).status_code == 404
        refused = await view(client, customer_key, theirs["sessionId"], mine["viewToken"])
        assert refused.status_code == 404
        # Nor can a customer's key ask the demo's routes anything at all.
        status = await client.post(
            "/api/v1/demo/status", json={}, headers=sdk_headers(customer_key, origin=ORIGIN)
        )
        assert status.status_code == 404
        assert (
            await view(client, demo_key, mine["sessionId"], mine["viewToken"])
        ).status_code == 200


# --- ceilings --------------------------------------------------------------------------------------


async def test_one_address_gets_two_demo_reports_an_hour_and_five_a_day(
    services: Services, realtime: ScriptedRealtime, world: World, clock: ManualClock
) -> None:
    app = build_app(services, realtime)
    async with caller(app) as client:
        key = await project(client, world, world.a, demo_=True)
        statuses = []
        for _ in range(3):
            statuses += [(await start(client, key)).status_code for _ in range(3)]
            clock.advance(hours=1)
        assert statuses == [
            201,
            201,
            429,
            201,
            201,
            429,
            201,
            429,
            429,
        ]  # the fifth was the day's last
        assert (await start(client, key)).json() == {"error": "ip_limited"}
    async with caller(app, "198.51.100.7") as other:
        assert (await start(other, key)).status_code == 201  # another visitor has their own


async def test_the_demo_has_its_own_daily_ceiling_and_says_it_is_busy(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    app = build_app(services, realtime, demo_daily_sessions=2)
    key = ""
    for n, address in enumerate(("198.51.100.1", "198.51.100.2", "198.51.100.3")):
        async with caller(app, address) as client:
            key = key or await project(client, world, world.a, demo_=True)
            answer = await start(client, key)
            assert answer.status_code == (201 if n < 2 else 503)
    assert answer.json() == {"error": "demo_busy"}
    async with caller(app) as client:
        status = await client.post(
            "/api/v1/demo/status", json={}, headers=sdk_headers(key, origin=ORIGIN)
        )
    assert status.json() == {"busy": True, "maxSessionSeconds": 90}


async def test_demo_traffic_never_uses_up_the_platform_ceiling_customers_share(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    already = await world.raw["sessions"].count_documents({})
    app = build_app(services, realtime, platform_daily_sessions=already + 1)
    async with caller(app, "198.51.100.1") as client:
        demo_key = await project(client, world, world.a, demo_=True)
        customer_key = await project(client, world, world.b, demo_=False)
    for address in ("198.51.100.1", "198.51.100.2", "198.51.100.3"):
        async with caller(app, address) as client:
            assert (await start(client, demo_key)).status_code == 201
    async with caller(app, "198.51.100.9") as client:
        assert (
            await start(client, customer_key)
        ).status_code == 201  # the one place left is theirs
        assert (await start(client, customer_key)).json() == {"error": "capacity"}
        assert (
            await start(client, demo_key)
        ).status_code == 201  # and the demo is not refused by theirs


async def test_a_turnstile_check_guards_a_demo_start_only_when_its_secret_is_set(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    asked: list[dict[str, str]] = []

    def cloudflare(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == demo.TURNSTILE_URL
        form = dict(httpx.QueryParams(request.content.decode()))
        asked.append(form)
        return httpx.Response(200, json={"success": form["response"] == "good"})

    client_ = httpx.AsyncClient(transport=httpx.MockTransport(cloudflare))
    app = build_app(services, realtime, client_, turnstile_secret="ts-secret")
    async with caller(app) as client:
        demo_key = await project(client, world, world.a, demo_=True)
        customer_key = await project(client, world, world.b, demo_=False)
        refused = await start(client, demo_key)
        assert refused.status_code == 403 and refused.json() == {"error": "challenge_failed"}
        assert (await start(client, demo_key, challenge="bad")).status_code == 403
        assert (await start(client, demo_key, challenge="good")).status_code == 201
        assert (await start(client, customer_key)).status_code == 201  # customers are never asked
    assert [a["response"] for a in asked] == ["bad", "good"]  # no token: Cloudflare is not asked
    assert asked[-1] == {"secret": "ts-secret", "response": "good", "remoteip": VISITOR}
    assert (
        await world.raw["sessions"].count_documents({"demo": True}) == 1
    )  # a refusal leaves nothing


# --- the public issue ------------------------------------------------------------------------------


async def _demo_report(services: Services, world: World, text: str) -> str:
    """An ended demo session of world.a's first project, made public_demo, with a GitHub destination."""
    await world.raw["projects"].update_one(
        {"_id": world.a.project_id}, {"$set": {"public_demo": True}}
    )
    await _destination(services, world, "github", repo="showbug/demo-reports")
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    store = MongoSessions(services.mongo, scope, services.clock.now(), 90)
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url=f"{ORIGIN}/demo",
        user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        end_user={"userId": "u-42"},
        realtime_provider="mock",
        env={"browser": "Chrome", "os": "macOS"},
        extra={"demo": True, "ip_hash": "abc", "view_token_hash": "0" * 64},
    )
    context = {
        "consoleErrors": [{"level": "error", "message": "TypeError: lineItems", "at": 1}],
        "failedRequests": [{"method": "POST", "url": f"{ORIGIN}/api/pay", "status": 500, "at": 1}],
    }
    transcript = [{"role": "user", "text": text, "at": 1}]
    assert await store.end(session_id, transcript=transcript, context=context, usage=None)
    return session_id


def _provider(flagged: bool, issues: list[dict], moderated: list[str]) -> Any:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/moderations"):
            moderated.append(json.loads(request.content)["input"])
            return httpx.Response(200, json={"results": [{"flagged": flagged}]})
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(400, json={})  # the fallback summary
        if request.method == "POST" and request.url.path == "/repos/showbug/demo-reports/issues":
            issues.append(json.loads(request.content))
            return httpx.Response(
                201,
                json={"number": 7, "html_url": "https://github.com/showbug/demo-reports/issues/7"},
            )
        pytest.fail(f"unexpected {request.method} {request.url}")

    return handle


def _worker(services: Services, handler: Any) -> DeliveryWorker:
    worker = DeliveryWorker(
        services,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        owner="w1",
        resolve=public,
    )
    worker._tickets = replace(worker._tickets, openai_api_key="sk-test")
    return worker


async def test_a_demo_report_becomes_a_public_issue_without_the_recording_or_who_sent_it(
    services: Services, world: World
) -> None:
    session_id = await _demo_report(services, world, "The invoice total does not add up")
    issues: list[dict] = []
    moderated: list[str] = []
    assert await _worker(services, _provider(False, issues, moderated)).run_once()

    [issue] = issues
    body = issue["body"]
    assert moderated and "The invoice total does not add up" in moderated[0]
    for wanted in (
        "## Summary",
        "## Steps to reproduce",
        "TypeError: lineItems",
        "/api/pay -> 500",
    ):
        assert wanted in body
    assert "The invoice total does not add up" in body and "Browser: Chrome" in body
    for leak in ("/dashboard/", "Recording and replay", "Mozilla", "Macintosh", "u-42", session_id):
        assert leak not in body
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["ticket_status"] == "created" and row["ticket_url"].endswith("/issues/7")


async def test_a_flagged_demo_report_is_not_filed_but_its_visitor_still_sees_it(
    services: Services, world: World
) -> None:
    session_id = await _demo_report(services, world, "something hateful")
    issues: list[dict] = []
    assert await _worker(services, _provider(True, issues, [])).run_once()
    assert issues == []
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert (row["ticket_status"], row["ticket_skip_reason"]) == ("skipped", "moderation")
    [delivery] = await world.raw["deliveries"].find({"session_id": session_id}).to_list(None)
    assert delivery["status"] == "cancelled"
    shown = demo.public_view(row)
    assert shown["issue"] == {"status": "skipped", "url": None, "reason": "moderation"}
    assert shown["transcript"] == [{"role": "user", "text": "something hateful"}]


async def test_a_moderation_outage_files_nothing_and_is_tried_again(
    services: Services, world: World
) -> None:
    session_id = await _demo_report(services, world, "The pay button throws")

    def down(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(400, json={})
        assert request.url.path.endswith("/moderations"), f"sent {request.url}"
        return httpx.Response(503)

    assert await _worker(services, down).run_once()
    [delivery] = await world.raw["deliveries"].find({"session_id": session_id}).to_list(None)
    assert delivery["status"] == "pending" and "moderation" in delivery["last_error"]


async def test_a_customer_report_to_github_is_neither_moderated_nor_rewritten(
    services: Services, world: World
) -> None:
    session_id = await _demo_report(services, world, "The invoice total does not add up")
    await world.raw["projects"].update_one(
        {"_id": world.a.project_id}, {"$unset": {"public_demo": ""}}
    )
    issues: list[dict] = []
    moderated: list[str] = []
    assert await _worker(services, _provider(False, issues, moderated)).run_once()
    assert moderated == [] and "Recording and replay" in issues[0]["body"]
    assert session_id


# --- retention -------------------------------------------------------------------------------------


async def test_the_demo_org_keeps_its_sessions_for_hours_and_is_swept_every_hour(
    services: Services, world: World, clock: ManualClock
) -> None:
    made = await demo.setup(services, "owner@northwind.test", ORIGIN, retention_hours=24)
    scope = ProjectScope(made["orgId"], made["projectId"])
    store = MongoSessions(services.mongo, scope, clock.now(), 90)
    old, fresh = new_id("ses"), new_id("ses")
    for session_id in (old, fresh):
        await store.create(
            id=session_id, url="", user_agent="", end_user=None, realtime_provider="m"
        )
        await store.end(session_id, transcript=[], context=None, usage=None)
    await world.raw["sessions"].update_one(
        {"_id": old}, {"$set": {"started_at": NOW - timedelta(hours=25)}}
    )

    assert await lifecycle.queue_hourly_expiry(services, clock.now()) == 1
    assert await lifecycle.queue_hourly_expiry(services, clock.now()) == 0  # once an hour
    clock.advance(hours=1)
    assert await lifecycle.queue_hourly_expiry(services, clock.now()) == 1
    assert await lifecycle.expire(services, {"org_id": made["orgId"]})
    left = {
        r["_id"] for r in await world.raw["sessions"].find({"org_id": made["orgId"]}).to_list(None)
    }
    assert left == {fresh}
    # Every other org keeps its days: the hourly sweep does not even ask for them.
    jobs = await world.raw["jobs"].find({"kind": "expire"}).to_list(None)
    assert {j["org_id"] for j in jobs} == {made["orgId"]}


async def test_setup_makes_the_demo_project_with_its_limits_and_a_key_that_works(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    made = await demo.setup(services, "owner@northwind.test", ORIGIN)
    row = await world.raw["projects"].find_one({"_id": made["projectId"]})
    assert row["public_demo"] is True and row["allowed_origins"] == [ORIGIN]
    assert row["limits"]["max_session_seconds"] == 90
    org = await world.raw["orgs"].find_one({"_id": made["orgId"]})
    assert org["retention_hours"] == 24
    app = build_app(services, realtime)
    async with caller(app) as client:
        assert "viewToken" in (await start(client, made["publicKey"])).json()
    # A test stack's fixed key: made once, then reported as it is.
    fixed = await demo.setup(services, "qa@northwind.test", ORIGIN, public_key="pk_fixed_demo")
    assert fixed["publicKey"] == "pk_fixed_demo"
    assert (
        await demo.setup(services, "qa@northwind.test", ORIGIN, public_key="pk_fixed_demo") == fixed
    )
    keys = world.raw["project_keys"]
    assert await keys.count_documents({"project_id": fixed["projectId"], "status": "active"}) == 1
    async with caller(app) as client:
        assert "viewToken" in (await start(client, "pk_fixed_demo")).json()
    with pytest.raises(ValueError):
        await demo.setup(
            replace(services, settings=replace(services.settings, environment="production")),
            "owner@northwind.test",
            ORIGIN,
            public_key="pk_chosen_value",
        )


async def test_a_demo_site_on_its_own_origin_gets_cors_and_the_main_site_does_not(
    services: Services, realtime: ScriptedRealtime
) -> None:
    """demo.showbugai.com is another origin: the preflight and every demo call answer CORS for it, and only it."""
    site = "https://demo.showbugai.com"
    made = await demo.setup(services, "owner@northwind.test", site)
    key = made["publicKey"]
    app = build_app(services, realtime)
    async with caller(app) as client:
        for path in ("/api/v1/demo/status", "/api/v1/demo/sessions/x", "/api/v1/sessions"):
            pre = await client.options(
                path,
                headers={
                    "Origin": site,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type,x-public-key",
                },
            )
            assert pre.status_code == 204
            assert pre.headers["access-control-allow-origin"] == site
            assert "X-Public-Key" in pre.headers["access-control-allow-headers"]
        status = await client.post(
            "/api/v1/demo/status", json={}, headers=sdk_headers(key, origin=site)
        )
        assert status.status_code == 200 and status.json()["busy"] is False
        assert status.headers["access-control-allow-origin"] == site
        started = await client.post(
            "/api/v1/sessions", json={}, headers=sdk_headers(key, origin=site)
        )
        assert started.status_code == 201, started.text
        seen = await client.post(
            f"/api/v1/demo/sessions/{started.json()['sessionId']}",
            json={"token": started.json()["viewToken"]},
            headers=sdk_headers(key, origin=site),
        )
        assert seen.status_code == 200 and seen.headers["access-control-allow-origin"] == site
        # The key does not work from the main site (or any other origin): 403, and no CORS for it.
        other = await client.post(
            "/api/v1/demo/status", json={}, headers=sdk_headers(key, origin=ORIGIN)
        )
        assert other.status_code == 403
        assert other.headers.get("access-control-allow-origin") != ORIGIN
