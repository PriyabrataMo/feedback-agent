"""A title, summary and steps for every ended session, whatever it is connected to (app/integrations/summary.py)."""

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import ScriptedRealtime, api_client, bearer, sdk_headers
from tenancy_kit import ManualClock, World
from test_integrations import _destination, _ended_session, _scope

from app.integrations import summary
from app.main import create_app
from app.sessions import Session
from app.state import Services
from app.tenancy.recordings import session_of
from app.tenancy.sdk_keys import SdkKeys
from app.worker.summarize import build_facts, fallback_summary, parse_llm_output


@pytest.fixture
async def state(services: Services) -> Any:
    async with httpx.AsyncClient() as client:
        yield SimpleNamespace(services=services, ticket_http=client)


async def _row(services: Services, world: World, session_id: str) -> dict:
    return (
        await services.mongo.project(_scope(world)).coll("sessions").find_one({"_id": session_id})
    )


async def _settled() -> None:
    await asyncio.gather(*list(summary._tasks))


async def test_a_session_with_nothing_connected_gets_its_report_when_it_ends(
    services: Services, world: World, state: Any
) -> None:
    session_id = await _ended_session(services, world)
    assert (await _row(services, world, session_id)).get("ticket_draft") is None
    assert session_of(await _row(services, world, session_id)).summary_status == "pending"

    summary.start(state, _scope(world), session_id)
    await _settled()

    api = session_of(await _row(services, world, session_id)).to_api()
    assert api["summaryStatus"] == "ready"
    assert api["title"] and api["summary"] and api["reproSteps"]
    assert api["severity"] in ("low", "medium", "high", "critical")
    assert isinstance(api["missingInfo"], list)


async def test_asking_twice_drafts_once(services: Services, world: World, state: Any) -> None:
    session_id = await _ended_session(services, world)
    summary.start(state, _scope(world), session_id)
    summary.start(state, _scope(world), session_id)  # while the first is running: no second call
    assert len(summary._tasks) == 1
    await _settled()
    first = (await _row(services, world, session_id))["ticket_draft"]
    summary.start(state, _scope(world), session_id)  # drafted already: nothing to do
    await _settled()
    assert (await _row(services, world, session_id))["ticket_draft"] == first


def _grace_passes(clock: ManualClock, waits: list[float], meanwhile: Any = None) -> Any:
    """Stands in for the wait: the clock moves on by what was asked, and `meanwhile` runs in that time."""

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock.advance(seconds=seconds)
        if meanwhile is not None:
            await meanwhile()

    return sleep


async def test_a_session_the_worker_will_draft_is_left_to_it_for_the_grace_and_then_drafted_here(
    services: Services,
    world: World,
    state: Any,
    clock: ManualClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A delivery that is paused, deferred or failing never drafts it: the grace is waited once, not forever."""
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    session_id = await _ended_session(services, world)  # queues a delivery, which would draft it
    waits: list[float] = []
    monkeypatch.setattr(summary, "_sleep", _grace_passes(clock, waits))
    summary.start(state, _scope(world), session_id)
    await _settled()
    assert waits == [summary.WORKER_GRACE.total_seconds()]
    assert (await _row(services, world, session_id)).get("ticket_draft") is not None

    # Overdue already: drafted at once.
    late = await _ended_session(services, world)
    clock.advance(seconds=summary.WORKER_GRACE.total_seconds() + 1)
    summary.start(state, _scope(world), late)
    await _settled()
    assert len(waits) == 1 and (await _row(services, world, late)).get("ticket_draft")


async def test_what_the_worker_drafted_during_the_grace_is_kept(
    services: Services,
    world: World,
    state: Any,
    clock: ManualClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _destination(
        services, world, "webhook", url="https://hooks.example/in", events=["session.completed"]
    )
    session_id = await _ended_session(services, world)
    theirs = {"title": "The worker's", "summary": "S", "repro_steps": []}

    async def the_worker_drafts() -> None:
        await world.raw["sessions"].update_one(
            {"_id": session_id}, {"$set": {"ticket_draft": theirs}}
        )

    monkeypatch.setattr(summary, "_sleep", _grace_passes(clock, [], the_worker_drafts))
    summary.start(state, _scope(world), session_id)
    await _settled()
    assert (await _row(services, world, session_id))["ticket_draft"] == theirs


async def test_a_model_outage_leaves_the_session_pending_for_the_next_read(
    services: Services, world: World
) -> None:
    from dataclasses import replace

    services = replace(services, settings=replace(services.settings, openai_api_key="sk-x"))
    calls: list[int] = []

    def busy(_request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429)

    async with httpx.AsyncClient(transport=httpx.MockTransport(busy)) as client:
        state = SimpleNamespace(services=services, ticket_http=client)
        session_id = await _ended_session(services, world)
        summary.start(state, _scope(world), session_id)
        await _settled()
    row = await _row(services, world, session_id)
    assert calls and row.get("ticket_draft") is None
    assert session_of(row).summary_status == "pending"


async def test_a_session_still_recording_is_not_drafted(
    services: Services, world: World, state: Any
) -> None:
    from app.tenancy.ids import new_id
    from app.tenancy.recordings import MongoSessions

    store = MongoSessions(services.mongo, _scope(world), services.clock.now(), 600)
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url="https://shop.example/",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
    )
    summary.start(state, _scope(world), session_id)
    await _settled()
    row = await _row(services, world, session_id)
    assert row.get("ticket_draft") is None
    assert session_of(row).summary_status is None


def _session(**fields: Any) -> Session:
    base: dict[str, Any] = dict(
        id="ses_1", project_id="prj_1", status="ended", url="", user_agent="", end_user=None,
        realtime_provider="", started_at="", ended_at="", prefix="p", transcript=[], context=None,
        usage=None,
    )  # fmt: skip
    return Session(**{**base, **fields})


def test_the_report_is_read_out_of_the_stored_draft() -> None:
    draft = {
        "title": "Save does nothing",
        "severity": "high",
        "area": "billing",
        "frequency": "always",
        "confidence": "medium",
        "expected": "A confirmation",
        "actual": "Nothing happens",
        "missing_info": ["Which browser?"],
    }
    api = _session(ticket_draft=draft).to_api()
    assert api["title"] == "Save does nothing" and api["missingInfo"] == ["Which browser?"]
    assert api["severity"] == "high" and api["expected"] == "A confirmation"
    assert api["summaryStatus"] == "ready"
    assert "ticketDraft" not in api and "ticket_draft" not in api


def test_ended_without_a_draft_is_pending_and_recording_has_no_status() -> None:
    pending = _session().to_api()
    assert pending["summaryStatus"] == "pending" and pending["title"] is None
    assert _session(status="active").to_api()["summaryStatus"] is None
    assert _session(status="abandoned").to_api()["summaryStatus"] is None


def test_a_step_the_model_numbered_is_not_numbered_twice() -> None:
    out = parse_llm_output(
        '{"title": "T", "summary": "S", "repro_steps": ["1. Open the page", "2) Click Save", "Wait"],'
        ' "severity": "low", "area": "billing"}'
    )
    assert out.repro_steps == ["Open the page", "Click Save", "Wait"]
    facts = build_facts(
        _session(
            url="https://a.example/x",
            transcript=[{"role": "user", "text": "Save is broken", "at": 1}],
        )
    )
    assert all(not step[:1].isdigit() for step in fallback_summary(facts).repro_steps)


ORIGIN = "https://app.example.com"


@pytest_asyncio.fixture
async def client(services: Services, realtime: ScriptedRealtime):
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    async with api_client(app) as http:
        yield http


@pytest.mark.blocking_data_plane  # the data plane's own session store is sqlite, which blocks by design
async def test_ending_a_session_through_the_widget_api_drafts_it_for_the_dashboard(
    client: httpx.AsyncClient, world: World
) -> None:
    org = f"/api/v1/orgs/{world.a.org_id}"
    created = await client.post(
        f"{org}/projects",
        json={"name": "Checkout", "allowedOrigins": [ORIGIN]},
        headers=bearer(world.a.token),
    )
    key = created.json()["keys"][0]["publicKey"]
    sdk = sdk_headers(key, origin=ORIGIN)
    started = await client.post("/api/v1/sessions", json={"url": f"{ORIGIN}/cart"}, headers=sdk)
    session_id = started.json()["sessionId"]
    transcript = [{"role": "user", "text": "The pay button does nothing", "at": 1}]
    ended = await client.post(
        f"/api/v1/sessions/{session_id}/end", json={"transcript": transcript}, headers=sdk
    )
    assert ended.status_code == 200

    await _settled()  # the draft is made in the background of the request that ended it
    detail = (
        await client.get(f"{org}/sessions/{session_id}", headers=bearer(world.a.token))
    ).json()
    assert detail["summaryStatus"] == "ready"
    assert detail["title"] and detail["summary"] and detail["severity"]
    listed = (await client.get(f"{org}/sessions", headers=bearer(world.a.token))).json()
    assert [s["title"] for s in listed["sessions"] if s["id"] == session_id] == [detail["title"]]


async def _ensure(services: Services, world: World, state: Any, row: dict) -> Any:
    from app.worker.settings import TicketSettings

    views = services.mongo.project(_scope(world))
    tickets = TicketSettings.from_env(openai_api_key="")  # no key: the deterministic summary
    return await summary.ensure_draft(views, row, tickets, state.ticket_http)


async def test_a_partial_draft_stored_while_one_is_made_is_completed_not_rebuilt_whole(
    services: Services, world: World, state: Any
) -> None:
    """The race branch: someone stored only some fields (a seeded title) between our read and our write."""
    session_id = await _ended_session(services, world)
    row = await _row(services, world, session_id)  # no draft yet: this is what the drafter saw
    await world.raw["sessions"].update_one(
        {"_id": session_id}, {"$set": {"ticket_draft": {"title": "Seeded title"}}}
    )

    draft = await _ensure(services, world, state, row)

    assert draft.title == "Seeded title"  # what was stored wins
    assert draft.project_id and draft.session_id == session_id and draft.body_markdown
    stored = (await _row(services, world, session_id))["ticket_draft"]
    assert stored["title"] == "Seeded title" and stored["session_id"] == session_id
    assert await _ensure(services, world, state, await _row(services, world, session_id)) == draft


async def test_a_partial_draft_already_on_the_row_is_completed(
    services: Services, world: World, state: Any
) -> None:
    session_id = await _ended_session(services, world)
    await world.raw["sessions"].update_one(
        {"_id": session_id}, {"$set": {"ticket_draft.title": "Seeded title"}}
    )

    draft = await _ensure(services, world, state, await _row(services, world, session_id))

    assert draft.title == "Seeded title" and draft.summary and draft.repro_steps
