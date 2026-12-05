"""
Usage tracking (docs/usage.md): events written once whatever retries or races, a monthly rollup that is always the
sum of its events, plans as data with a Pilot default, the owners' and admins' API, the operator's commands and the
estimated cost. The app is the real one over a real replica set.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from app_kit import ScriptedRealtime, bearer, sdk_headers
from fastapi import FastAPI
from tenancy_kit import NOW, World, add_member, session_doc

from app import cost
from app.db import TenancyViolation
from app.db.migrations import m0013_usage
from app.main import create_app
from app.state import Services
from app.tenancy import plans, usage, usage_ops
from app.tenancy.scope import OrgScope, ProjectScope
from app.tenancy.sdk_keys import SdkKeys

ORIGIN = "https://shop.example"
OFFER = "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\n"
PERIOD = NOW.strftime("%Y-%m")  # 2040-01
REPORT = {
    "transcript": [{"role": "user", "text": "The total is wrong", "at": 1}],
    "context": {"consoleErrors": [{"level": "error", "message": "TypeError: x", "at": 1}]},
}

pytestmark = pytest.mark.blocking_data_plane


def build_app(services: Services, realtime: ScriptedRealtime) -> FastAPI:
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    return app


@asynccontextmanager
async def caller(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await app.state.reaper.aclose()


async def project_key(
    client: httpx.AsyncClient, world: World, *, name: str = "Checkout"
) -> tuple[str, str]:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects",
        json={"name": name, "allowedOrigins": [ORIGIN]},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    return made.json()["id"], made.json()["keys"][0]["publicKey"]


async def start(client: httpx.AsyncClient, key: str) -> str:
    started = await client.post(
        "/api/v1/sessions", json={}, headers=sdk_headers(key, origin=ORIGIN)
    )
    assert started.status_code == 201, started.text
    return str(started.json()["sessionId"])


async def connect(client: httpx.AsyncClient, key: str, session_id: str) -> None:
    answer = await client.post(
        f"/api/v1/sessions/{session_id}/realtime",
        content=OFFER,
        headers={**sdk_headers(key, origin=ORIGIN), "Content-Type": "application/sdp"},
    )
    assert answer.status_code == 201, answer.text


async def end(
    client: httpx.AsyncClient, key: str, session_id: str, body: dict[str, Any] | None = None
) -> int:
    ended = await client.post(
        f"/api/v1/sessions/{session_id}/end",
        json=REPORT if body is None else body,
        headers=sdk_headers(key, origin=ORIGIN),
    )
    return ended.status_code


async def events(world: World, org_id: str | None = None) -> list[dict[str, Any]]:
    return await world.raw["usage_events"].find({"org_id": org_id or world.a.org_id}).to_list()


async def rollup(world: World, period: str = PERIOD, org_id: str | None = None) -> dict[str, Any]:
    org_id = org_id or world.a.org_id
    return await world.raw["usage_periods"].find_one({"_id": f"{org_id}:{period}"}) or {}


async def assert_rollup_is_the_sum_of_events(world: World, org_id: str) -> None:
    """For every period of the org, each counter equals what its events add up to."""
    expected: dict[str, dict[str, float]] = {}
    for event in await events(world, org_id):
        into = expected.setdefault(event["period"], {})
        for name, n in usage.increments(
            event["kind"], event["quantity"], event.get("meta") or {}
        ).items():
            into[name] = into.get(name, 0) + n
            if name in usage.PROJECT_COUNTERS and event.get("project_id"):
                key = f"by_project.{event['project_id']}.{name}"
                into[key] = into.get(key, 0) + n
    for period, sums in expected.items():
        row = await rollup(world, period, org_id)
        for key, n in sums.items():
            value: Any = row
            for part in key.split("."):
                value = (value or {}).get(part)
            assert (value or 0) == n, (period, key)


# --- periods ------------------------------------------------------------------------------------------


def test_a_period_is_a_calendar_month_in_utc() -> None:
    assert usage.period_of(datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)) == "2026-12"
    late_in_kolkata = datetime(
        2027, 1, 1, 3, 0, tzinfo=UTC
    ).astimezone()  # any zone: the UTC month counts
    assert usage.period_of(late_in_kolkata) == "2027-01"
    assert usage.period_bounds("2026-12") == (
        datetime(2026, 12, 1, tzinfo=UTC),
        datetime(2027, 1, 1, tzinfo=UTC),
    )
    assert usage.period_bounds("2028-02")[1] == datetime(2028, 3, 1, tzinfo=UTC)
    assert usage.previous_periods("2027-02", 6) == [
        "2026-09", "2026-10", "2026-11", "2026-12", "2027-01", "2027-02",
    ]  # fmt: skip
    for bad in ("2026-13", "2026-1", "26-01", "2026/01", "", None, 202601, "1999-12"):
        assert not usage.is_period(bad)


async def test_an_event_lands_in_the_month_it_happened_and_a_new_month_starts_at_zero(
    world: World,
) -> None:
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    last = datetime(2040, 1, 31, 23, 59, 59, tzinfo=UTC)
    for key, at in (("ses_a", last), ("ses_b", last + timedelta(seconds=1))):
        assert await usage.record(world.mongo, scope, "session.started", key, at=at)
    january, february = await rollup(world, "2040-01"), await rollup(world, "2040-02")
    assert january["sessions"] == 1 and february["sessions"] == 1
    assert february["period_start"] == datetime(2040, 2, 1, tzinfo=UTC)
    assert february["period_end"] == datetime(2040, 3, 1, tzinfo=UTC)
    assert {e["period"] for e in await events(world)} == {"2040-01", "2040-02"}


# --- written once -------------------------------------------------------------------------------------


async def test_an_event_is_written_once_however_often_it_is_recorded(world: World) -> None:
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    assert await usage.record(world.mongo, scope, "delivery.created", "dlv_1", at=NOW)
    assert not await usage.record(world.mongo, scope, "delivery.created", "dlv_1", at=NOW)
    assert (await rollup(world))["deliveries"] == 1
    assert [e["_id"] for e in await events(world)] == ["delivery.created:dlv_1"]


async def test_two_workers_recording_the_same_fact_at_once_count_it_once(world: World) -> None:
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    wrote = await asyncio.gather(
        *(
            usage.record(world.mongo, scope, "delivery.created", "dlv_race", at=NOW)
            for _ in range(6)
        )
    )
    assert sorted(wrote) == [False] * 5 + [True]
    row = await rollup(world)
    assert row["deliveries"] == 1 and row["by_project"][world.a.project_id]["deliveries"] == 1


async def test_the_rollup_is_the_sum_of_its_events(services: Services, world: World) -> None:
    a = world.a
    one, two = ProjectScope(a.org_id, a.project_id), ProjectScope(a.org_id, a.project2_id)
    for n in range(4):
        await usage.record(
            world.mongo, one if n % 2 else two, "session.started", f"ses_{n}", at=NOW
        )
        await usage.record(world.mongo, one, "voice.seconds", f"ses_{n}", at=NOW, quantity=30 + n)
    await usage.record(world.mongo, two, "storage.bytes", "ses_9", at=NOW, quantity=1_000_000)
    await usage.record(
        world.mongo, one, "ai.summary", "ses_1", at=NOW,
        meta={"model": "gpt-4o-mini", "prompt_tokens": 900, "completion_tokens": 120},
    )  # fmt: skip
    await usage.record(world.mongo, one, "report.completed", "ses_1", at=NOW - timedelta(days=40))
    await usage_ops.adjust(services, a.org_id, PERIOD, "reports", -1, "a test report")
    await assert_rollup_is_the_sum_of_events(world, a.org_id)
    row = await rollup(world)
    assert row["voice_seconds"] == 30 + 31 + 32 + 33 and row["ai_prompt_tokens"] == 900
    assert row["by_project"][a.project2_id] == {"sessions": 2, "storage_bytes": 1_000_000}


async def test_usage_events_can_be_added_but_never_changed_or_removed(world: World) -> None:
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    await usage.record(world.mongo, scope, "session.started", "ses_1", at=NOW)
    coll = world.mongo.org(OrgScope(world.a.org_id)).coll("usage_events")
    change = {"$set": {"quantity": 99}}
    for call in (
        coll.update_one({"_id": "session.started:ses_1"}, change),
        coll.update_many({}, change),
        coll.find_one_and_update({"_id": "session.started:ses_1"}, change),
        coll.delete_one({"_id": "session.started:ses_1"}),
        coll.delete_many({}),
    ):
        with pytest.raises(TenancyViolation):
            await call
    assert (await world.raw["usage_events"].find_one({}))["quantity"] == 1


async def test_another_orgs_usage_is_not_there(world: World) -> None:
    await usage.record(
        world.mongo,
        ProjectScope(world.b.org_id, world.b.project_id),
        "session.started",
        "s",
        at=NOW,
    )
    mine = world.mongo.org(OrgScope(world.a.org_id))
    assert await mine.coll("usage_events").find({}, limit=10) == []
    assert await mine.coll("usage_periods").find({}, limit=10) == []


# --- what the page reports, counted from the SDK's own calls --------------------------------------------


async def test_a_session_with_a_call_and_a_report_counts_once_even_when_its_end_is_retried(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    app = build_app(services, realtime)
    async with caller(app) as client:
        project_id, key = await project_key(client, world)
        sid = await start(client, key)
        await connect(client, key, sid)
        assert await end(client, key, sid) == 200
        retried = await end(client, key, sid)
        assert retried in (200, 404, 409)
    kinds = sorted(e["kind"] for e in await events(world))
    assert kinds == ["report.completed", "session.started", "voice.connected", "voice.seconds"]
    row = await rollup(world)
    assert (row["sessions"], row["voice_calls"], row["reports"]) == (1, 1, 1)
    assert row["by_project"][project_id]["reports"] == 1
    await assert_rollup_is_the_sum_of_events(world, world.a.org_id)


async def test_the_reaper_and_end_racing_count_the_calls_seconds_once(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    app = build_app(services, realtime)
    async with caller(app) as client:
        _, key = await project_key(client, world)
        sid = await start(client, key)
        await connect(client, key, sid)
        app.state.reaper.hang_up(sid)  # the deadline's timer firing ...
        status, _ = await asyncio.gather(
            end(client, key, sid), asyncio.sleep(0)
        )  # ... as the page ends it
        assert status == 200
    seconds = [e for e in await events(world) if e["kind"] == "voice.seconds"]
    assert len(seconds) == 1 and 0 <= seconds[0]["quantity"] <= 180 + 15
    # The finalize job's fallback then finds it counted.
    row = await world.raw["sessions"].find_one({"_id": sid})
    await usage.session_closed(services, ProjectScope.of_row(row), row)
    assert len([e for e in await events(world) if e["kind"] == "voice.seconds"]) == 1


async def test_an_empty_report_or_one_without_a_call_is_a_session_not_a_report(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    app = build_app(services, realtime)
    async with caller(app) as client:
        _, key = await project_key(client, world)
        no_call = await start(client, key)
        assert await end(client, key, no_call) == 200
        silent = await start(client, key)
        await connect(client, key, silent)
        assert await end(client, key, silent, {"transcript": [], "context": {}}) == 200
    row = await rollup(world)
    assert row["sessions"] == 2 and row["voice_calls"] == 1 and not row.get("reports")


async def test_an_abandoned_call_is_counted_by_the_finalize_job_when_no_hang_up_was(
    services: Services, world: World
) -> None:
    a = world.a
    started = NOW - timedelta(minutes=10)
    await world.raw["sessions"].insert_one(
        session_doc(
            a.org_id, a.project_id, "ses_gone", status="abandoned", started_at=started,
            deadline_at=started + timedelta(seconds=180), realtime_calls=1, media_bytes=5000,
        )
    )  # fmt: skip
    row = await world.raw["sessions"].find_one({"_id": "ses_gone"})
    await usage.session_closed(services, ProjectScope.of_row(row), row)
    await usage.session_closed(services, ProjectScope.of_row(row), row)  # a retried job
    got = {e["kind"]: e for e in await events(world)}
    assert got["voice.seconds"]["quantity"] == 180  # deadline - start, within the cap
    assert got["voice.seconds"]["meta"] == {"derived": "finalize"}
    assert got["storage.bytes"]["quantity"] == 5000
    assert (await rollup(world))["storage_bytes"] == 5000


def test_a_calls_seconds_are_clamped() -> None:
    t = NOW
    assert usage.voice_seconds(t, t + timedelta(seconds=95.7), 195) == 95
    assert usage.voice_seconds(t, t + timedelta(hours=3), 195) == 195
    assert usage.voice_seconds(t, t - timedelta(seconds=5), 195) == 0


def test_voice_tokens_are_read_by_modality_and_a_page_cannot_inflate_them() -> None:
    reported = {
        "input_token_details": {
            "audio_tokens": 1000,
            "text_tokens": 300,
            "cached_tokens_details": {"audio_tokens": 200, "text_tokens": 100},
        },
        "output_token_details": {"audio_tokens": 700, "text_tokens": 50},
    }
    assert usage.voice_tokens(reported) == {
        "audio_in": 800, "audio_in_cached": 200, "text_in": 200, "text_in_cached": 100,
        "audio_out": 700, "text_out": 50,
    }  # fmt: skip
    assert usage.voice_tokens({"output_token_details": {"audio_tokens": 10**12}}) == {
        "audio_out": usage.MAX_SESSION_TOKENS
    }
    assert (
        usage.voice_tokens({"output_token_details": {"audio_tokens": "9", "text_tokens": True}})
        == {}
    )
    assert usage.voice_tokens(None) == {} and usage.voice_tokens([1]) == {}  # type: ignore[arg-type]


# --- plans ---------------------------------------------------------------------------------------------


async def test_an_org_with_no_plan_reads_as_pilot_and_the_migration_pins_existing_ones(
    services: Services, world: World
) -> None:
    org = await world.raw["orgs"].find_one({"_id": world.a.org_id})
    assert "plan_id" not in org
    plan = await plans.plan_for(services, org)
    assert plan["_id"] == "pilot" and plan["reports_per_period"] == 100 and plan["seats"] is None

    await world.raw["orgs"].update_one({"_id": world.b.org_id}, {"$set": {"plan_id": "team"}})
    for _ in range(2):  # a re-run changes nothing
        await m0013_usage._seed_plans(world.raw)
        await m0013_usage._pin_plans(world.raw)
    assert (await world.raw["orgs"].find_one({"_id": world.a.org_id}))["plan_id"] == "pilot"
    assert (await world.raw["orgs"].find_one({"_id": world.b.org_id}))["plan_id"] == "team"
    assert await world.raw["plans"].count_documents({}) == 5


async def test_an_operators_edit_to_a_plan_survives_reseeding_and_is_what_orgs_get(
    services: Services, world: World
) -> None:
    await m0013_usage._seed_plans(world.raw)
    await world.raw["plans"].update_one({"_id": "pilot"}, {"$set": {"reports_per_period": 250}})
    await m0013_usage._seed_plans(world.raw)
    org = await world.raw["orgs"].find_one({"_id": world.a.org_id})
    assert (await plans.plan_for(services, org))["reports_per_period"] == 250


def test_overrides_are_parsed_and_only_valid_ones_apply() -> None:
    assert plans.parse_override("reports_per_period", "500") == 500
    assert plans.parse_override("seats", "unlimited") is None
    assert plans.parse_override("retention_days_choices", "30, 90") == [30, 90]
    assert plans.parse_override("features", "cli,mcp") == ["cli", "mcp"]
    for key, raw in (
        ("price", "1"),
        ("seats", "-2"),
        ("features", "teleport"),
        ("reports_per_period", "x"),
    ):
        with pytest.raises(ValueError):
            plans.parse_override(key, raw)
    org = {"plan_overrides": {"reports_per_period": 500, "seats": "lots", "unknown": 1}}
    got = plans.effective(plans.SEEDED["team"], org)
    assert got["reports_per_period"] == 500 and got["seats"] is None
    assert got["overridden"] == ["reports_per_period"]


async def test_the_operator_sets_a_plan_and_an_override_and_both_are_audited(
    services: Services, world: World
) -> None:
    a = world.a
    assert await usage_ops.set_plan(services, a.org_id, "business")
    assert await usage_ops.set_override(services, a.org_id, "reports_per_period", "900")
    assert not await usage_ops.set_plan(services, "org_nobody", "team")
    with pytest.raises(ValueError):
        await usage_ops.set_plan(services, a.org_id, "platinum")
    org = await world.raw["orgs"].find_one({"_id": a.org_id})
    plan = await plans.plan_for(services, org)
    assert (plan["_id"], plan["reports_per_period"], plan["overridden"]) == (
        "business",
        900,
        ["reports_per_period"],
    )
    assert await usage_ops.set_override(services, a.org_id, "reports_per_period", "reset")
    org = await world.raw["orgs"].find_one({"_id": a.org_id})
    assert (await plans.plan_for(services, org))["reports_per_period"] == 750
    audited = await world.raw["audit_events"].find({"org_id": a.org_id}).sort("at", 1).to_list()
    actions = sorted(e["action"] for e in audited if e["action"].startswith("org.plan"))
    assert actions == ["org.plan_changed", "org.plan_overridden", "org.plan_overridden"]
    assert all(
        e["actor"]["type"] == "operator" for e in audited if e["action"].startswith("org.plan")
    )


async def test_a_plan_cannot_be_changed_through_an_orgs_own_view(world: World) -> None:
    orgs = world.mongo.org(OrgScope(world.a.org_id)).coll("orgs")
    with pytest.raises(TenancyViolation):
        await orgs.update_one({"_id": world.a.org_id}, {"$set": {"plan_id": "enterprise"}})


# --- the API -------------------------------------------------------------------------------------------


async def test_owners_and_admins_read_usage_members_and_viewers_and_other_orgs_do_not(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    a = world.a
    scope = ProjectScope(a.org_id, a.project_id)
    for n in range(85):
        await usage.record(world.mongo, scope, "report.completed", f"ses_{n}", at=NOW)
    await usage.record(
        world.mongo, scope, "report.completed", "ses_old", at=NOW - timedelta(days=31)
    )
    url = f"/api/v1/orgs/{a.org_id}/usage"
    app = build_app(services, realtime)
    async with caller(app) as client:
        admin = await add_member(world.raw, a, "admin")
        member = await add_member(world.raw, a, "member")
        viewer = await add_member(world.raw, a, "viewer")
        mine = await client.get(url, headers=bearer(a.token))
        assert mine.status_code == 200, mine.text
        assert (await client.get(url, headers=bearer(admin.token))).status_code == 200
        for who in (member, viewer):
            refused = await client.get(url, headers=bearer(who.token))
            assert refused.status_code == 403, refused.text
        other = await client.get(f"/api/v1/orgs/{world.b.org_id}/usage", headers=bearer(a.token))
        assert other.status_code == 404
        bad = await client.get(url, params={"period": "2040-13"}, headers=bearer(a.token))
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_period"
        before = await client.get(url, params={"period": "2039-12"}, headers=bearer(a.token))
    body = mine.json()
    assert body["period"] == PERIOD and body["current"] is True
    assert body["plan"]["id"] == "pilot" and body["meters"]["reports"] == {
        "used": 85,
        "included": 100,
    }
    assert (body["percent"], body["level"]) == (85, "warning")
    assert body["meters"]["seats"]["used"] == 4 and body["meters"]["seats"]["allowed"] is None
    assert [p["reports"] for p in body["byProject"] if p["projectId"] == a.project_id] == [85]
    assert [t["period"] for t in body["trend"]] == [
        "2039-08",
        "2039-09",
        "2039-10",
        "2039-11",
        "2039-12",
        PERIOD,
    ]
    assert [t["reports"] for t in body["trend"]][-2:] == [1, 85]
    past = before.json()
    assert (
        past["current"] is False
        and past["meters"]["reports"]["used"] == 1
        and past["level"] == "ok"
    )


def test_the_banner_levels_are_80_and_100_percent() -> None:
    assert usage.threshold(79, 100) == (79, "ok")
    assert usage.threshold(80, 100) == (80, "warning")
    assert usage.threshold(100, 100) == (100, "reached")
    assert usage.threshold(260, 100) == (260, "reached")
    assert usage.threshold(5000, None) == (None, "ok")


# --- demo, report, backfill, adjust ---------------------------------------------------------------------


async def test_the_operator_report_keeps_the_demo_apart_and_estimates_cost(
    services: Services, world: World
) -> None:
    a, b = world.a, world.b
    await world.raw["orgs"].update_one({"_id": b.org_id}, {"$set": {"retention_hours": 24}})
    await world.raw["orgs"].update_one({"_id": a.org_id}, {"$set": {"plan_id": "team"}})
    for n in range(3):
        await usage.record(
            world.mongo, ProjectScope(a.org_id, a.project_id), "report.completed", f"a{n}", at=NOW
        )
        await usage.record(
            world.mongo,
            ProjectScope(a.org_id, a.project_id),
            "voice.seconds",
            f"a{n}",
            at=NOW,
            quantity=180,
        )
    demo_scope = ProjectScope(b.org_id, b.project_id)
    await usage.record(world.mongo, demo_scope, "report.completed", "d1", at=NOW, demo=True)
    await usage.record(
        world.mongo, demo_scope, "voice.seconds", "d1", at=NOW, quantity=60, demo=True
    )
    rows = {r["org_id"]: r for r in await usage_ops.report(services, PERIOD)}
    assert rows[b.org_id]["demo"] is True and rows[a.org_id]["demo"] is False
    real = usage_ops.totals([r for r in rows.values() if not r["demo"]])
    assert real["reports"] == 3 and real["voice_minutes"] == 9.0
    team = rows[a.org_id]
    assert team["plan"] == "team" and team["price_usd"] == 59
    assert team["est_cost_usd"] == pytest.approx(
        9 * 0.042 + 9 * 0.5 * 0.003 + 3 * 2 * 0.0001, abs=1e-4
    )
    assert team["margin"] is not None and 0.9 < team["margin"] < 1
    rec = await usage_ops.reconcile(services, PERIOD)
    assert rec["customers"]["voice_seconds"] == 540 and rec["demo"]["voice_seconds"] == 60


async def test_the_backfill_derives_events_once_and_skips_what_was_recorded_live(
    services: Services, world: World
) -> None:
    a = world.a
    t = NOW - timedelta(days=3)
    for coll in ("sessions", "deliveries"):  # only this test's rows
        await world.raw[coll].delete_many({})
    await world.raw["sessions"].insert_many(
        [
            session_doc(
                a.org_id, a.project_id, "ses_done", status="ended", started_at=t, ended_at=t + timedelta(seconds=95),
                deadline_at=t + timedelta(seconds=180), realtime_calls=1, media_bytes=2000, event_bytes=500,
            ),
            session_doc(
                a.org_id, a.project2_id, "ses_empty", status="ended", started_at=t, ended_at=t + timedelta(seconds=20),
                deadline_at=t + timedelta(seconds=180), realtime_calls=1, ticket_skip_reason="empty",
            ),
            session_doc(a.org_id, a.project_id, "ses_old", status="ended", started_at=t - timedelta(days=90)),
        ]
    )  # fmt: skip
    live = ProjectScope(a.org_id, a.project_id)
    await usage.record(
        world.mongo, live, "session.started", "ses_done", at=t
    )  # counted when it happened
    since = NOW - timedelta(days=30)
    first = await usage_ops.backfill(services, since)
    assert first == {
        "session.started": 1, "voice.connected": 2, "voice.seconds": 2, "report.completed": 1, "storage.bytes": 1,
    }  # fmt: skip
    assert await usage_ops.backfill(services, since) == {}
    row = await rollup(world)
    assert (row["sessions"], row["reports"], row["voice_seconds"], row["storage_bytes"]) == (
        2,
        1,
        115,
        2500,
    )
    derived = [
        e
        for e in await events(world)
        if e["kind"] != "session.started" or e["_id"].endswith("empty")
    ]
    assert all(e["meta"]["derived"] is True for e in derived)
    await assert_rollup_is_the_sum_of_events(world, a.org_id)


async def test_a_correction_is_a_new_event_and_an_audit_entry(
    services: Services, world: World
) -> None:
    a = world.a
    await usage.record(
        world.mongo, ProjectScope(a.org_id, a.project_id), "report.completed", "s1", at=NOW
    )
    assert await usage_ops.adjust(
        services, a.org_id, PERIOD, "reports", -1, "test report by our team"
    )
    with pytest.raises(ValueError):
        await usage_ops.adjust(services, a.org_id, PERIOD, "dollars", 1, "x")
    with pytest.raises(ValueError):
        await usage_ops.adjust(services, a.org_id, PERIOD, "reports", 1, "  ")
    assert (await rollup(world))["reports"] == 0
    adjustment = [e for e in await events(world) if e["kind"] == "adjustment"]
    assert len(adjustment) == 1 and adjustment[0]["meta"]["reason"] == "test report by our team"
    audited = await world.raw["audit_events"].find_one(
        {"org_id": a.org_id, "action": "usage.adjusted"}
    )
    assert audited["meta"]["delta"] == -1 and audited["actor"]["type"] == "operator"


# --- cost ----------------------------------------------------------------------------------------------


def test_cost_is_estimated_from_tokens_when_there_are_some_and_from_minutes_otherwise() -> None:
    by_minutes = cost.estimate({"voice_seconds": 180, "reports": 1})
    assert by_minutes["voice"] == pytest.approx(3 * 0.042)
    assert by_minutes["transcription"] == pytest.approx(3 * 0.5 * 0.003, abs=1e-4)
    tokens = {"audio_in": 1_000_000, "audio_out": 500_000, "text_in_cached": 1_000_000}
    by_tokens = cost.estimate({"voice_seconds": 180, "voice_tokens": tokens})
    assert by_tokens["voice"] == pytest.approx(32 + 32 + 0.40)
    summary = cost.estimate({"ai_prompt_tokens": 2_000_000, "ai_completion_tokens": 1_000_000})
    assert summary["summary"] == pytest.approx(0.30 + 0.60)
    storage = cost.estimate({"storage_bytes": 4 * cost.GB})
    assert storage["storage"] == pytest.approx(4 * 0.025 * 3)
    assert by_tokens["total"] == pytest.approx(
        sum(v for k, v in by_tokens.items() if k != "total"), abs=1e-3
    )
    assert cost.estimate({}) == dict.fromkeys(
        ("voice", "transcription", "summary", "storage", "email", "total"), 0.0
    )


def test_prices_come_from_settings_and_margin_needs_a_price() -> None:
    prices = cost.Prices.from_env({"COST_REALTIME_PER_MINUTE_FALLBACK": "0.1", "OTHER": "x"})
    assert prices.realtime_per_minute_fallback == 0.1 and prices.realtime_audio_in == 32
    with pytest.raises(ValueError):
        cost.Prices.from_env({"COST_S3_GB_MONTH": "cheap"})
    assert cost.estimate({"voice_seconds": 60}, prices)["voice"] == pytest.approx(0.1)
    assert cost.per_report(10.0, 4) == 2.5 and cost.per_report(10.0, 0) is None
    assert cost.margin(59, 5.9) == pytest.approx(0.9) and cost.margin(0, 1.0) is None


def test_every_seeded_plan_has_every_entitlement() -> None:
    for plan in m0013_usage.SEED:
        assert set(plans.OVERRIDABLE) <= set(plan) and set(plan["features"]) <= set(
            m0013_usage.FEATURES
        )


async def test_a_public_demo_projects_usage_is_marked_demo(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    app = build_app(services, realtime)
    async with caller(app) as client:
        project_id, key = await project_key(client, world)
        await world.raw["projects"].update_one({"_id": project_id}, {"$set": {"public_demo": True}})
        sid = await start(client, key)
        await connect(client, key, sid)
        assert await end(client, key, sid) == 200
    marked = await events(world)
    assert marked and all(e.get("demo") is True for e in marked)
    assert (await rollup(world))["demo"] is True
