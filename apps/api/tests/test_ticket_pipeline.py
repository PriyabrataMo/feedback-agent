"""
From an ended session to its ticket, past the happy path.

* The dev project's worker (app/worker/worker.py) on its sqlite store (app/sessions.py): a job that is not one,
  a second run, a model that is down, a crash, a stop that cannot wait, a restart.
* The draft every destination shares (app/integrations/summary.py): another worker's draft kept, a session
  deleted while it was drafted, a crash in the background.
* What a model may put in a ticket (app/worker/summarize.py, app/worker/render.py): bounded, on one line where it
  must be, defanged, the transcript cut to its budget; and the deterministic summary's titles.
* The dev sinks' edges (app/tickets).

No network: the model, Linear and webhook receivers are httpx.MockTransport handlers.
"""

import asyncio
import json
import logging
import re
import sqlite3
import unicodedata
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from tenancy_kit import World

from app import sessions as sessions_mod
from app.integrations import summary
from app.projects import Project, ProjectRegistry, SinkConfig
from app.sessions import Session, SessionStore
from app.state import Services
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import ProjectScope
from app.tickets import TicketDraft, TicketError
from app.tickets.base import CONFIDENCES, FREQUENCIES, SEVERITIES, retry_async
from app.tickets.linear import LinearSink
from app.tickets.registry import SinkRuntime, build_sink
from app.tickets.webhook import WebhookSink
from app.worker import TicketSettings, TicketWorker
from app.worker import worker as dev_worker
from app.worker.summarize import (
    MAX_BEHAVIOUR,
    MAX_MISSING,
    MAX_MISSING_ITEM,
    MAX_STEP,
    MAX_STEPS,
    MAX_SUMMARY,
    MAX_TITLE,
    build_facts,
    fallback_summary,
    parse_llm_output,
)

dev_store = (
    pytest.mark.blocking_data_plane
)  # the dev store is sqlite, and blocks by design (app/sessions.py)

RLO, ZWSP = chr(0x202E), chr(0x200B)  # right-to-left override, zero-width space
LINEAR_SINK = SinkConfig("linear", {"team_id": "team-1"}, secret_env="LINEAR_API_KEY")
LINEAR_OK = {
    "data": {
        "issueCreate": {
            "success": True,
            "issue": {
                "id": "i1",
                "identifier": "ENG-42",
                "url": "https://linear.app/acme/issue/ENG-42",
            },
        }
    }
}
TICKETS = TicketSettings(
    dashboard_base_url="https://dash.example", env={}
)  # no model key: the fallback


def never(request: httpx.Request) -> httpx.Response:
    pytest.fail(f"nothing should have been sent, but {request.method} {request.url} was")


async def no_sleep(_seconds: float) -> None:
    return None


def _client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _model_answer(report: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(report)}}]})


# --- the dev project's worker -----------------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SessionStore]:
    """The dev store, closed after the test: an open sqlite connection warns when it is collected."""
    opened = SessionStore(str(tmp_path / "sessions.db"))
    yield opened
    opened._db.close()


def _dev(store: SessionStore, handler: Any, *, openai_key: str | None = None) -> TicketWorker:
    """The dev project's worker on `store`: one job at a time, retries without waiting."""
    project = Project(
        "proj_dev", "pk_dev_demo", ("http://localhost:3000",), 180, 30, ticket_sink=LINEAR_SINK
    )
    tickets = TicketSettings(
        dashboard_base_url="https://dash.example",
        openai_api_key=openai_key,
        env={"LINEAR_API_KEY": "lin_api_SECRET123"},
        workers=1,
        retry_base_delay=0,
        sleep=no_sleep,
    )
    return TicketWorker(
        store=store, projects=ProjectRegistry([project]), settings=tickets, client=_client(handler)
    )


def _ended(store: SessionStore, session_id: str = "ses_1") -> str:
    store.create(
        id=session_id,
        project_id="proj_dev",
        url="http://localhost:3000/checkout?order=9",
        user_agent="UA/1",
        end_user=None,
        realtime_provider="mock",
        prefix=f"p/{session_id}",
    )
    said = [{"role": "user", "text": "The pay button does nothing", "at": 1}]
    assert store.end(session_id, transcript=said, context=None, usage=None)
    return session_id


def _linear_ok(calls: list[httpx.Request]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=LINEAR_OK)

    return handler


def test_enqueue_never_raises_even_when_the_store_fails(
    store: SessionStore, caplog: pytest.LogCaptureFixture
) -> None:
    """POST /end calls it: a ticket problem must not turn the widget's response into an error."""
    worker = _dev(store, never)
    _ended(store)
    store._db.close()
    caplog.set_level(logging.ERROR, logger="showbug_api.worker")

    worker.enqueue("ses_1")
    [record] = [
        r for r in caplog.records if r.getMessage() == "could not enqueue ticket job for ses_1"
    ]
    assert record.exc_info is not None and worker._queue.empty()


@dev_store
async def test_a_session_processed_twice_gets_one_ticket(store: SessionStore) -> None:
    calls: list[httpx.Request] = []
    worker = _dev(store, _linear_ok(calls))
    session_id = _ended(store)
    assert store.mark_ticket_pending(session_id)

    await worker.process(session_id)
    await worker.process(
        session_id
    )  # an at-least-once queue hands it over again: the claim refuses it
    assert len(calls) == 1
    session = store.get(session_id)
    assert session is not None
    assert (session.ticket_status, session.ticket_external_id) == ("created", "ENG-42")


@dev_store
async def test_a_session_that_is_gone_or_still_recording_is_not_a_ticket_job(
    store: SessionStore,
) -> None:
    worker = _dev(store, never)
    await worker.process("ses_gone")
    store.create(
        id="ses_live",
        project_id="proj_dev",
        url="http://localhost:3000/",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
        prefix="p/ses_live",
    )
    await worker.process("ses_live")
    live = store.get("ses_live")
    assert live is not None and live.ticket_status is None


@dev_store
async def test_with_the_model_down_the_dev_ticket_goes_out_with_the_deterministic_summary(
    store: SessionStore,
) -> None:
    """The dev project is retried by hand, so it sends what there is rather than waiting for the model."""
    issues: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(503)
        issues.append(json.loads(request.content)["variables"]["input"])
        return httpx.Response(200, json=LINEAR_OK)

    worker = _dev(store, handler, openai_key="sk-test")
    session_id = _ended(store)
    assert store.mark_ticket_pending(session_id)
    await worker.process(session_id)

    session = store.get(session_id)
    assert session is not None and session.ticket_status == "created"
    assert session.ticket_draft is not None and session.ticket_draft["source"] == "fallback"
    [issue] = issues
    assert issue["title"] == "[Feedback] The pay button does nothing"


@dev_store
async def test_an_unexpected_error_fails_the_ticket_with_its_type_only_and_keeps_the_draft(
    store: SessionStore, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_request: httpx.Request) -> httpx.Response:
        raise RuntimeError("lin_api_SECRET123 in a bug's message")

    worker = _dev(store, broken)
    session_id = _ended(store)
    assert store.mark_ticket_pending(session_id)
    caplog.set_level(logging.ERROR, logger="showbug_api.worker")
    await worker.process(session_id)

    session = store.get(session_id)
    assert session is not None
    assert (session.ticket_status, session.ticket_error) == (
        "failed",
        "internal error: RuntimeError",
    )
    assert (
        session.ticket_draft and session.summary
    )  # a retry reuses them rather than summarising again
    failed = f"ticket for {session_id} failed unexpectedly"
    [record] = [r for r in caplog.records if r.getMessage() == failed]
    assert record.exc_info is not None


@dev_store
async def test_a_job_that_outlives_the_drain_on_stop_is_cut_off_and_finished_on_the_next_start(
    store: SessionStore, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dev_worker, "DRAIN_TIMEOUT", 0.05)
    entered = asyncio.Event()
    calls: list[httpx.Request] = []

    async def linear(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            entered.set()
            await asyncio.Event().wait()  # the first try never answers
        return httpx.Response(200, json=LINEAR_OK)

    worker = _dev(store, linear)
    session_id = _ended(store)
    caplog.set_level(logging.WARNING, logger="showbug_api.worker")
    await worker.start()
    worker.enqueue(session_id)
    await asyncio.wait_for(entered.wait(), 5)
    await asyncio.wait_for(worker.stop(), 2)
    assert (
        "ticket worker stopping with unfinished jobs; they resume on next start" in caplog.messages
    )
    cut_off = store.get(session_id)
    assert cut_off is not None and cut_off.ticket_status == "creating"  # neither failed nor lost

    await (
        worker.start()
    )  # the next start queues what was cut off; the sink's issue id makes it once
    await asyncio.wait_for(worker.stop(), 2)
    session = store.get(session_id)
    assert session is not None
    assert (session.ticket_status, session.ticket_external_id, len(calls)) == (
        "created",
        "ENG-42",
        2,
    )


@dev_store
async def test_a_job_that_crashes_is_logged_and_the_worker_goes_on_to_the_next(
    store: SessionStore, caplog: pytest.LogCaptureFixture
) -> None:
    worker = _dev(store, _linear_ok([]))
    bad, good = _ended(store, "ses_bad"), _ended(store, "ses_good")
    real_get = store.get

    def get(session_id: str) -> Session | None:
        if session_id == bad:
            raise sqlite3.OperationalError("database is locked")
        return real_get(session_id)

    store.get = get  # type: ignore[method-assign]
    caplog.set_level(logging.ERROR, logger="showbug_api.worker")
    await worker.start()
    worker.enqueue(bad)
    worker.enqueue(good)
    await asyncio.wait_for(worker.stop(), 5)  # drains both

    [record] = [r for r in caplog.records if r.getMessage() == f"ticket job crashed for {bad}"]
    assert record.exc_info is not None
    assert [real_get(s).ticket_status for s in (bad, good)] == ["pending", "created"]  # type: ignore[union-attr]


# --- the dev store ----------------------------------------------------------------------------------


def test_the_store_lists_only_the_projects_asked_for_newest_first(
    store: SessionStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    times = iter(f"2040-01-15T12:00:0{i}.000Z" for i in range(10))
    monkeypatch.setattr(sessions_mod, "_now", lambda: next(times))
    for session_id, project_id in [
        ("ses_1", "prj_a"),
        ("ses_2", "prj_b"),
        ("ses_3", "prj_a"),
        ("ses_4", "prj_c"),
    ]:
        store.create(
            id=session_id,
            project_id=project_id,
            url="https://app.example/",
            user_agent="",
            end_user=None,
            realtime_provider="mock",
            prefix=f"p/{session_id}",
        )

    def listed(project_ids: list[str], **kw: Any) -> list[str]:
        return [s.id for s in store.list_for_projects(project_ids, **kw)]

    assert listed([]) == []  # no project: nothing, never everything
    assert listed(["prj_a", "prj_c"]) == ["ses_4", "ses_3", "ses_1"]
    assert listed(["prj_a", "prj_c"], limit=2) == ["ses_4", "ses_3"]
    assert listed(["prj_a' OR '1'='1"]) == []  # ids are bound, never spliced into the query


def test_the_store_deletes_a_session_and_refuses_names_that_are_not_its_own(
    store: SessionStore,
) -> None:
    _ended(store)
    with pytest.raises(ValueError, match="unknown counter 'status'"):
        store.count_up("ses_1", "status", limit=10)  # a column, but not a counter
    with pytest.raises(ValueError, match=r"unknown ticket fields: \['status'\]"):
        store.set_ticket("ses_1", ticket_status="created", status="active")
    store.set_ticket("ses_1")  # nothing to set: no statement (an empty SET is not SQL)
    session = store.get("ses_1")
    assert session is not None and (session.status, session.ticket_status) == ("ended", None)

    store.delete("ses_1")
    assert store.get("ses_1") is None
    store.delete("ses_1")  # deleting again is harmless


# --- the shared draft (Mongo) -----------------------------------------------------------------------


def _scope(world: World) -> ProjectScope:
    return ProjectScope(world.a.org_id, world.a.project_id)


async def _ended_session(
    services: Services, world: World, transcript: list[dict] | None = None
) -> str:
    store = MongoSessions(services.mongo, _scope(world), services.clock.now(), 600)
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url="https://shop.example/cart",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
    )
    said = transcript or [{"role": "user", "text": "The pay button does nothing", "at": 1}]
    assert await store.end(session_id, transcript=said, context=None, usage=None)
    return session_id


async def test_a_whole_draft_another_worker_stored_meanwhile_is_the_one_used(
    services: Services, world: World
) -> None:
    session_id = await _ended_session(services, world)
    views = services.mongo.project(_scope(world))
    stale = await views.coll("sessions").find_one(
        {"_id": session_id}
    )  # read before the other stored
    async with _client(never) as client:
        await summary.ensure_draft(views, dict(stale), TICKETS, client)  # the other worker
        await world.raw["sessions"].update_one(
            {"_id": session_id}, {"$set": {"ticket_draft.title": "The other worker's title"}}
        )
        theirs = (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_draft"]

        mine = await summary.ensure_draft(views, stale, TICKETS, client)
    assert mine.title == "The other worker's title"
    assert mine.to_dict() == TicketDraft.from_dict(theirs).to_dict()
    assert (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_draft"] == theirs


async def test_a_session_deleted_while_it_was_drafted_is_not_brought_back(
    services: Services, world: World
) -> None:
    session_id = await _ended_session(services, world)
    views = services.mongo.project(_scope(world))
    row = await views.coll("sessions").find_one({"_id": session_id})
    await world.raw["sessions"].delete_one({"_id": session_id})

    async with _client(never) as client:
        draft = await summary.ensure_draft(views, row, TICKETS, client)
    assert (
        draft.title == "[Feedback] The pay button does nothing"
    )  # the caller still gets its draft
    assert await world.raw["sessions"].find_one({"_id": session_id}) is None


async def test_a_draft_that_crashes_in_the_background_is_logged_and_can_be_started_again(
    services: Services,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    session_id = await _ended_session(services, world)
    real = summary.ensure_draft
    bugs = [RuntimeError("a bug")]

    async def flaky(*args: Any, **kwargs: Any) -> TicketDraft:
        if bugs:
            raise bugs.pop()
        return await real(*args, **kwargs)

    monkeypatch.setattr(summary, "ensure_draft", flaky)
    caplog.set_level(logging.ERROR, logger="showbug.summary")
    async with _client(never) as client:
        state = SimpleNamespace(services=services, ticket_http=client)
        summary.start(state, _scope(world), session_id)
        await asyncio.gather(*list(summary._tasks))
        [record] = [
            r for r in caplog.records if r.getMessage() == f"summary failed for {session_id}"
        ]
        assert record.exc_info is not None
        assert session_id not in summary._running  # not left marked as being drafted
        assert (await world.raw["sessions"].find_one({"_id": session_id})).get(
            "ticket_draft"
        ) is None

        summary.start(state, _scope(world), session_id)  # the next read of the session tries again
        await asyncio.gather(*list(summary._tasks))
    assert (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_draft"]["title"]


# --- what a model may put in a ticket ---------------------------------------------------------------


async def test_what_the_model_writes_is_bounded_and_defanged_before_any_tracker_sees_it(
    services: Services, world: World
) -> None:
    transcript = [
        {"role": "user", "text": f"segment {i}: " + "x" * 480, "at": i} for i in range(12)
    ]
    session_id = await _ended_session(services, world, transcript)
    hostile = {
        "title": f"Pay\nbutton{RLO} broken " + "t" * 500,
        "summary": "See ![x](https://evil.example/p.png) <img src=x onerror=alert(1)> "
        "[log in](https://evil.example) " + "s" * 3000,
        "repro_steps": [
            f"{i}. Click [here](https://evil.example) " + "p" * 1000 for i in range(1, 41)
        ],
        "severity": "catastrophic",
        "area": "a" * 200,
        "expected": "e" * 900,
        "actual": "<b>bold</b>",
        "frequency": "hourly",
        "confidence": "certain",
        "missing_info": ["m" * 500] * 9,
    }
    views = services.mongo.project(_scope(world))
    row = await views.coll("sessions").find_one({"_id": session_id})
    async with _client(lambda _request: _model_answer(hostile)) as client:
        draft = await summary.ensure_draft(
            views, row, replace(TICKETS, openai_api_key="sk-test"), client
        )

    assert (await world.raw["sessions"].find_one({"_id": session_id}))["ticket_draft"] == (
        draft.to_dict()
    )
    assert len(draft.title) <= MAX_TITLE and draft.title.startswith("Pay button broken ttt")
    assert len(draft.summary) <= MAX_SUMMARY
    assert len(draft.repro_steps) == MAX_STEPS
    assert all(len(s) <= MAX_STEP and s.startswith("Click ") for s in draft.repro_steps)
    assert (draft.severity, draft.frequency, draft.confidence) == ("medium", "unknown", "low")
    assert len(draft.area) == 60 and len(draft.expected) <= MAX_BEHAVIOUR
    assert len(draft.missing_info) == MAX_MISSING
    assert all(len(m) <= MAX_MISSING_ITEM for m in draft.missing_info)

    body = draft.body_markdown
    # An image that is never fetched, links that never form, and bare URLs set as code so no tracker links them.
    assert "!\\[x\\](`https://evil.example/p.png`)" in body
    assert "\\[log in\\](`https://evil.example`)" in body and "\\[here\\]" in body
    assert "\\<img src=x onerror=alert(1)\\>" in body and "\\<b\\>bold\\</b\\>" in body
    assert not re.search(r"(?<!\\)[<>]", body), "every angle bracket is escaped"
    # The transcript keeps its most recent segments within its budget, and says what it left out.
    assert "_4 earlier segment(s) omitted; see the recording._" in body
    assert "segment 4:" in body and "segment 3:" not in body


# Text that makes trouble in a ticket: line breaks, controls, bidi overrides and zero-width characters,
# markdown and HTML punctuation, among any other characters.
_TRICKY = st.sampled_from(
    [
        *"\n\r\t`[]<>!() 1.",
        *map(chr, (0x00, 0x1B, 0x7F, 0x85, 0xA0, 0x2028, 0x202E, 0x2066, 0x200B, 0xFEFF)),
    ]
    + [chr(0xD83D), chr(0xDE00)]  # halves of a surrogate pair, each alone: JSON can escape them
)
# A list of draws, not text(alphabet=...): that folds the characters above into one range of a million code
# points, where they are as rare as any other.
_TEXT = st.lists(st.one_of(_TRICKY, st.characters()), max_size=1500).map("".join)
_VALUE = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | _TEXT,
    lambda inner: (
        st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=8,
)
_HIDDEN = {
    chr(c) for c in (*range(0x200B, 0x2010), *range(0x202A, 0x202F), *range(0x2060, 0x206A), 0xFEFF)
}  # zero-width, bidi override and isolate, and BOM
_OPTIONAL = ("severity", "area", "expected", "actual", "frequency", "confidence", "missing_info")


def _storable(text: str) -> bool:
    """UTF-8 is what Mongo, JSON bodies and HTTP carry, and it has no encoding for half of a surrogate pair."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


@settings(max_examples=200, deadline=None)
@given(
    title=_TEXT | _VALUE,
    summary_text=_TEXT | _VALUE,
    steps=st.lists(_TEXT | _VALUE, max_size=40) | _VALUE,
    rest=st.fixed_dictionaries({}, optional={k: _TEXT | _VALUE for k in _OPTIONAL}),
)
@example(
    title=f"Pay {chr(0xD83D)} broken", summary_text="Nothing happens", steps=["Click Pay"], rest={}
)
def test_whatever_the_model_answers_its_summary_is_refused_or_bounded_and_on_one_clean_line(
    title: Any, summary_text: Any, steps: Any, rest: dict[str, Any]
) -> None:
    content = json.dumps({"title": title, "summary": summary_text, "repro_steps": steps, **rest})
    try:
        s = parse_llm_output(content)
    except ValueError:
        return  # refused: the caller falls back to the deterministic summary
    for text in (s.title, s.summary, s.area, s.expected, s.actual, *s.repro_steps, *s.missing_info):
        assert text == " ".join(text.split()), "one line, no runs of white space"
        assert not _HIDDEN.intersection(text)
        assert _storable(text), "half of a surrogate pair cannot be stored or sent"
        assert all(unicodedata.category(c) != "Cc" for c in text)
    assert 0 < len(s.title) <= MAX_TITLE and 0 < len(s.summary) <= MAX_SUMMARY
    assert len(s.repro_steps) <= MAX_STEPS and all(0 < len(x) <= MAX_STEP for x in s.repro_steps)
    assert len(s.expected) <= MAX_BEHAVIOUR and len(s.actual) <= MAX_BEHAVIOUR
    assert len(s.missing_info) <= MAX_MISSING
    assert all(0 < len(m) <= MAX_MISSING_ITEM for m in s.missing_info)
    assert 0 < len(s.area) <= 60
    assert s.severity in SEVERITIES and s.frequency in FREQUENCIES and s.confidence in CONFIDENCES


@pytest.mark.parametrize(
    "answer",
    [
        {"title": "Pay fails", "summary": "Pay does nothing", "repro_steps": "Click Pay"},
        {"title": "Pay fails", "summary": " \n ", "repro_steps": []},
        {"title": ZWSP + RLO, "summary": "Pay does nothing", "repro_steps": []},
    ],
    ids=["steps-not-a-list", "blank-summary", "invisible-title"],
)
def test_a_model_answer_without_a_title_summary_and_list_of_steps_is_refused(
    answer: dict[str, Any],
) -> None:
    with pytest.raises(ValueError, match="missing title/summary/repro_steps"):
        parse_llm_output(json.dumps(answer))


def _facts(**context: Any) -> Any:
    """What a silent session (nothing was transcribed) on /billing/invoices captured."""
    return build_facts(
        Session(
            id="ses_1",
            project_id="proj_dev",
            status="ended",
            url="https://app.example/billing/invoices?id=9",
            user_agent="UA/1",
            end_user=None,
            realtime_provider="mock",
            started_at="2040-01-15T12:00:00.000Z",
            ended_at="2040-01-15T12:01:00.000Z",
            prefix="p/ses_1",
            transcript=[],
            context=context or None,
            usage=None,
        )
    )


def test_a_silent_session_is_titled_by_its_latest_error_or_else_its_latest_failed_request() -> None:
    errors = [
        {"level": "error", "message": "an older one"},
        {"level": "uncaught", "message": "TypeError: total is undefined\n  at pay.js:3"},
    ]
    pay = {"method": "POST", "url": "https://app.example/api/pay?card=4242", "status": 500}
    assert fallback_summary(_facts(consoleErrors=errors, failedRequests=[pay])).title == (
        "[Feedback] Error on /billing/invoices: TypeError: total is undefined at pay.js:3"
    )

    offline = fallback_summary(_facts(failedRequests=[{**pay, "status": 0}]))
    assert offline.title == "[Feedback] POST request failed (network error) on /billing/invoices"
    assert "Observe: POST https://app.example/api/pay fails with a network error" in (
        offline.repro_steps
    )
    refused = fallback_summary(_facts(failedRequests=[{**pay, "method": "GET", "status": 503}]))
    assert refused.title == "[Feedback] GET request failed (503) on /billing/invoices"
    assert refused.severity == "high"


# --- the dev sinks' edges ---------------------------------------------------------------------------


def _draft() -> TicketDraft:
    return TicketDraft(
        project_id="proj_dev",
        session_id="ses_1",
        idempotency_key="proj_dev:ses_1",
        title="Checkout 500s",
        body_markdown="body",
        summary="s",
        repro_steps=["a"],
        severity="high",
        area="checkout",
        page_url="http://x/checkout",
        recording_url="http://dash/dashboard/ses_1",
        source="fallback",
    )


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (SinkConfig("linear", {}, secret_env="LINEAR_API_KEY"), "linear sink needs team_id"),
        (SinkConfig("webhook", {}, secret_env="TICKET_WEBHOOK_SECRET"), "webhook sink needs url"),
        (SinkConfig("jira", {"project": "ENG"}), "unknown ticket sink 'jira'"),
        (SinkConfig("linear", {"team_id": "t"}, secret_env="UNSET_KEY"), "UNSET_KEY is not set"),
    ],
    ids=["linear-without-team", "webhook-without-url", "unknown-kind", "secret-not-set"],
)
def test_a_sink_that_cannot_be_built_says_what_is_missing_and_never_a_secret(
    config: SinkConfig, message: str
) -> None:
    env = {"LINEAR_API_KEY": "lin_api_SECRET", "TICKET_WEBHOOK_SECRET": "whsec_SECRET"}
    with pytest.raises(TicketError) as refused:
        build_sink(config, SinkRuntime(client=_client(never), env=env))
    assert refused.value.message == message


async def test_linear_uses_its_project_and_a_failed_check_keeps_the_create_error() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if "issueCreate" in body["query"]:
            return httpx.Response(200, json={})  # neither data nor errors
        return httpx.Response(503)  # and the check for an issue it may have made fails too

    sink = LinearSink(
        api_key="lin_api_x",
        team_id="team-1",
        project_id="prj-9",
        client=_client(handler),
        attempts=1,
    )
    with pytest.raises(TicketError) as failed:
        await sink.create(_draft())
    assert (failed.value.message, failed.value.retryable) == ("Linear returned no data", False)
    create, check = seen
    assert create["variables"]["input"]["projectId"] == "prj-9"
    assert "issueCreate" not in check["query"]


async def test_the_webhook_sink_retries_a_request_that_never_landed_and_takes_any_answer() -> None:
    answers: list[Any] = [
        httpx.ConnectError("refused"),
        httpx.Response(200, json=["not", "an object"]),
    ]

    def handler(_request: httpx.Request) -> httpx.Response:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    sink = WebhookSink(
        url="https://hooks.example/tickets",
        secret="whsec",
        client=_client(handler),
        attempts=2,
        base_delay=0,
    )
    result = await sink.create(_draft())
    assert (result.external_id, result.url) == ("proj_dev:ses_1", None)  # its own key stands in
    assert answers == []


async def test_a_check_before_a_retry_whose_credentials_are_refused_stops_the_retries() -> None:
    tries: list[int] = []

    async def create() -> Any:
        tries.append(1)
        raise TicketError("Linear request failed: ReadTimeout", retryable=True)

    async def check() -> Any:
        raise TicketError("Linear rejected the API key (HTTP 401)", auth=True)

    with pytest.raises(TicketError) as stopped:
        await retry_async(create, attempts=3, base_delay=0, sleep=no_sleep, before_retry=check)
    assert stopped.value.auth and len(tries) == 1
