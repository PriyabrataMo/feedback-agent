"""
The realtime call is bounded from the server. Audio goes straight between the browser and the provider, so only a
hang-up from here ends a call a tampered page keeps open: the relay opens every call, one per session, and the
reaper hangs it up at the session's deadline, on `/end`, and at shutdown.

The provider is a recorded fake; the OpenAI adapter is checked against the requests it makes. The app is the
real one (`create_app`) over a real replica set; the data plane's sqlite store blocks by design, hence the marker.
"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import PROVIDER_LEAK, ScriptedRealtime, api_client, bearer, sdk_headers
from fastapi import FastAPI
from tenancy_kit import World

from app.main import create_app
from app.realtime.calls import CallReaper
from app.realtime.openai import OpenAIProvider
from app.state import Services
from app.tenancy.sdk_keys import SdkKeys

ORIGIN = "https://app.example.com"
OFFER = "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=-\r\n"
SDP = {"Content-Type": "application/sdp"}
pytestmark = pytest.mark.blocking_data_plane


# --- the OpenAI adapter: what it asks of the provider ------------------------------------------------


def openai(handler) -> OpenAIProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAIProvider("sk-the-api-key", "gpt-realtime", "marin", client)


async def test_starting_a_session_asks_the_provider_for_nothing_and_hands_out_no_secret() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"no request expected, got {request.url}")

    session = await openai(handler).create_client_session(
        instructions="be brief", session_id="ses_1"
    )
    assert session.connect_url == "/api/v1/sessions/ses_1/realtime"  # the relay, on this API
    assert session.client_secret == "" and session.expires_at == 0


async def test_connecting_opens_the_call_from_the_server_with_the_api_key_and_one_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201, text="v=0 the answer", headers={"Location": "/v1/realtime/calls/rtc_u1_abc123"}
        )

    call = await openai(handler).connect(instructions="be brief", offer_sdp=OFFER)
    assert (call.sdp, call.call_id) == ("v=0 the answer", "rtc_u1_abc123")
    (opened,) = seen  # no client secret is minted: nothing to leak to the page, nothing to reuse
    assert opened.url.path == "/v1/realtime/calls" and opened.url.query == b""
    assert opened.headers["authorization"] == "Bearer sk-the-api-key"
    assert opened.headers["content-type"].startswith("multipart/form-data; boundary=")
    assert b'name="sdp"\r\n\r\n' + OFFER.encode() + b"\r\n--" in opened.content
    settings = re.search(rb'name="session"\r\n\r\n(\{.*?\})\r\n--', opened.content, re.S)
    assert settings is not None
    session = json.loads(settings.group(1))
    assert session["type"] == "realtime" and session["model"] == "gpt-realtime"
    assert session["instructions"] == "be brief" and session["audio"]["output"]["voice"] == "marin"
    assert [tool["name"] for tool in session["tools"]] == ["end_session"]


def _answering_with(location: str | None):
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {} if location is None else {"Location": location}
        return httpx.Response(201, text="v=0", headers=headers)

    return handler


@pytest.mark.parametrize(
    "location",
    [None, "", "/v1/realtime/calls/", "/v1/realtime/calls/a b", "/v1/realtime/calls/" + "x" * 101],
)
async def test_a_call_id_that_is_not_one_is_not_kept(location: str | None) -> None:
    call = await openai(_answering_with(location)).connect(instructions="x", offer_sdp=OFFER)
    assert call.call_id is None


@pytest.mark.parametrize(
    "location",
    ["/v1/realtime/calls/rtc_u1_abc", "https://api.openai.com/v1/realtime/calls/rtc_u1_abc"],
)
async def test_the_call_id_is_the_last_part_of_the_location_however_it_is_written(
    location: str,
) -> None:
    call = await openai(_answering_with(location)).connect(instructions="x", offer_sdp=OFFER)
    assert call.call_id == "rtc_u1_abc"


async def test_a_refused_call_is_an_error_that_says_what_the_provider_said_for_the_log() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="unknown parameter: session.tools[0].foo " + "x" * 1000)

    with pytest.raises(RuntimeError) as error:
        await openai(handler).connect(instructions="x", offer_sdp=OFFER)
    message = str(error.value)
    assert "400" in message and "unknown parameter: session.tools[0].foo" in message
    assert len(message) < 400  # a snippet, not a page; the route never repeats it (tested below)


async def test_hanging_up_uses_the_api_key_and_treats_a_finished_call_as_done() -> None:
    seen: list[httpx.Request] = []
    answers = iter([200, 404, 500])

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(next(answers))

    provider = openai(handler)
    await provider.hang_up("rtc_u1_abc123")
    await provider.hang_up("rtc_u1_abc123")  # 404: it had already ended
    with pytest.raises(RuntimeError):
        await provider.hang_up("rtc_u1_abc123")
    assert seen[0].url.path == "/v1/realtime/calls/rtc_u1_abc123/hangup"
    assert seen[0].headers["authorization"] == "Bearer sk-the-api-key"
    with pytest.raises(ValueError):
        await provider.hang_up("../../v1/models")  # never put in a URL
    assert len(seen) == 3


# --- the reaper ------------------------------------------------------------------------------------


def reaper(realtime: ScriptedRealtime) -> CallReaper:
    return CallReaper(realtime, logging.getLogger("test"), retry_delays=(0.0, 0.0))


async def test_a_call_is_hung_up_when_its_time_is_up_and_only_once() -> None:
    realtime = ScriptedRealtime()
    calls = reaper(realtime)
    calls.watch("ses_1", "rtc_1", 0.01)
    assert calls.pending() == ["ses_1"]
    await asyncio.sleep(0.1)
    assert realtime.hung_up == ["rtc_1"] and calls.pending() == []
    calls.hang_up("ses_1")  # nothing left to end
    await calls.aclose()
    assert realtime.hung_up == ["rtc_1"]


async def test_hanging_up_early_cancels_the_timer() -> None:
    realtime = ScriptedRealtime()
    calls = reaper(realtime)
    calls.watch("ses_1", "rtc_1", 3600)
    calls.hang_up("ses_1")
    await calls.aclose()
    assert realtime.hung_up == ["rtc_1"] and calls.pending() == []


async def test_a_failed_hang_up_is_tried_again_and_a_dead_one_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    realtime = ScriptedRealtime()
    realtime.fail_next(times=2, on="hang_up")
    calls = reaper(realtime)
    calls.watch("ses_1", "rtc_1", 0)
    await asyncio.sleep(0.05)
    await calls.aclose()
    assert realtime.hung_up == ["rtc_1"]  # the third try got through

    realtime.fail_next(times=3, on="hang_up")
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="test"):
        calls.watch("ses_2", "rtc_2", 0)
        await asyncio.sleep(0.05)
        await calls.aclose()
    assert realtime.hung_up == ["rtc_1"]
    assert caplog.text.count("realtime hang-up failed") == 3


async def test_shutdown_ends_every_call_still_open() -> None:
    realtime = ScriptedRealtime()
    calls = reaper(realtime)
    for n in range(3):
        calls.watch(f"ses_{n}", f"rtc_{n}", 3600)
    await calls.aclose()
    assert sorted(realtime.hung_up) == ["rtc_0", "rtc_1", "rtc_2"] and calls.pending() == []


async def test_watching_a_session_again_ends_the_call_it_replaces() -> None:
    realtime = ScriptedRealtime()
    calls = reaper(realtime)
    calls.watch("ses_1", "rtc_old", 3600)
    calls.watch("ses_1", "rtc_new", 3600)
    await calls.aclose()
    assert sorted(realtime.hung_up) == ["rtc_new", "rtc_old"]


# --- the relay route -------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def app(services: Services, realtime: ScriptedRealtime) -> AsyncIterator[FastAPI]:
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    yield app
    await app.state.reaper.aclose()


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(app) as http:
        yield http


async def widget(client: httpx.AsyncClient, world: World) -> tuple[str, dict[str, str]]:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects",
        json={"name": "Checkout", "allowedOrigins": [ORIGIN]},
        headers=bearer(world.a.token),
    )
    headers = sdk_headers(made.json()["keys"][0]["publicKey"], origin=ORIGIN)
    started = await client.post("/api/v1/sessions", json={}, headers=headers)
    assert started.status_code == 201, started.text
    return started.json()["sessionId"], headers


async def test_the_relay_opens_the_call_and_the_reaper_watches_it_until_the_deadline(
    app: FastAPI,
    client: httpx.AsyncClient,
    world: World,
    realtime: ScriptedRealtime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_id, headers = await widget(client, world)
    # The session's clock is the test's; give it the real one so the deadline is about now + its length.
    await world.raw["sessions"].update_one(
        {"_id": session_id}, {"$set": {"started_at": datetime.now(UTC)}}
    )
    watched: list[tuple[Any, ...]] = []
    watch = app.state.reaper.watch
    monkeypatch.setattr(app.state.reaper, "watch", lambda *a: (watched.append(a), watch(*a))[1])

    answer = await client.post(
        f"/api/v1/sessions/{session_id}/realtime", content=OFFER, headers={**headers, **SDP}
    )
    assert answer.status_code == 201 and answer.text == "v=0 scripted answer"
    assert answer.headers["content-type"].startswith("application/sdp")
    assert answer.headers["access-control-allow-origin"] == ORIGIN
    assert realtime.offers == [OFFER]
    ((watched_id, call_id, seconds, _count_seconds),) = watched
    assert (watched_id, call_id) == (session_id, "rtc_test")
    assert 180 + 15 - 5 < seconds <= 180 + 15  # the project's session length, plus the grace
    assert app.state.reaper.pending() == [session_id]


async def test_a_session_gets_one_call_whatever_the_page_asks(
    app: FastAPI, client: httpx.AsyncClient, world: World, realtime: ScriptedRealtime
) -> None:
    session_id, headers = await widget(client, world)
    url = f"/api/v1/sessions/{session_id}/realtime"
    assert (await client.post(url, content=OFFER, headers={**headers, **SDP})).status_code == 201
    again = await client.post(url, content=OFFER, headers={**headers, **SDP})
    assert again.status_code == 409 and again.json() == {"error": "already_connected"}
    assert realtime.offers == [OFFER]  # the provider heard one offer only


async def test_a_bad_offer_is_refused_before_it_uses_the_sessions_one_call(
    client: httpx.AsyncClient, world: World, realtime: ScriptedRealtime
) -> None:
    session_id, headers = await widget(client, world)
    url = f"/api/v1/sessions/{session_id}/realtime"
    junk = await client.post(url, content="hello", headers={**headers, **SDP})
    assert junk.status_code == 400 and junk.json() == {"error": "bad_request"}
    big = await client.post(url, content="v=0" + "x" * 64_000, headers={**headers, **SDP})
    assert big.status_code == 413 and big.json() == {"error": "too_large"}
    assert (await client.post(url, content=OFFER, headers={**headers, **SDP})).status_code == 201


async def test_a_provider_failure_is_a_clear_error_that_does_not_echo_the_provider(
    client: httpx.AsyncClient, world: World, realtime: ScriptedRealtime
) -> None:
    session_id, headers = await widget(client, world)
    realtime.fail_next(on="connect")
    failed = await client.post(
        f"/api/v1/sessions/{session_id}/realtime", content=OFFER, headers={**headers, **SDP}
    )
    assert failed.status_code == 502 and failed.json() == {"error": "realtime_unavailable"}
    assert PROVIDER_LEAK not in failed.text


async def test_a_call_that_could_not_be_hung_up_is_not_handed_over(
    app: FastAPI,
    client: httpx.AsyncClient,
    world: World,
    realtime: ScriptedRealtime,
    caplog: pytest.LogCaptureFixture,
) -> None:
    session_id, headers = await widget(client, world)
    realtime.call_id = None  # a provider that does not say which call it opened
    with caplog.at_level(logging.ERROR):
        refused = await client.post(
            f"/api/v1/sessions/{session_id}/realtime", content=OFFER, headers={**headers, **SDP}
        )
    assert refused.status_code == 502 and refused.json() == {"error": "realtime_unavailable"}
    assert "SDP" not in refused.text and "v=0" not in refused.text  # the answer is withheld
    assert app.state.reaper.pending() == []
    assert "gave no call id" in caplog.text


async def test_only_the_sessions_own_active_unexpired_page_may_open_its_call(
    client: httpx.AsyncClient, world: World
) -> None:
    session_id, headers = await widget(client, world)
    url = f"/api/v1/sessions/{session_id}/realtime"
    elsewhere = {**headers, "Origin": "https://evil.example", **SDP}
    assert (await client.post(url, content=OFFER, headers=elsewhere)).status_code == 403
    unknown = await client.post(
        "/api/v1/sessions/ses_nope/realtime", content=OFFER, headers={**headers, **SDP}
    )
    assert unknown.status_code == 404

    past = datetime.now(UTC) - timedelta(hours=1)
    await world.raw["sessions"].update_one({"_id": session_id}, {"$set": {"started_at": past}})
    late = await client.post(url, content=OFFER, headers={**headers, **SDP})
    assert late.status_code == 410 and late.json() == {"error": "session_expired"}

    session_id, headers = await widget(client, world)
    await client.post(f"/api/v1/sessions/{session_id}/end", json={}, headers=headers)
    over = await client.post(
        f"/api/v1/sessions/{session_id}/realtime", content=OFFER, headers={**headers, **SDP}
    )
    assert over.status_code == 409 and over.json() == {"error": "session_ended"}


async def test_ending_the_session_hangs_the_call_up_at_once(
    app: FastAPI, client: httpx.AsyncClient, world: World, realtime: ScriptedRealtime
) -> None:
    session_id, headers = await widget(client, world)
    await client.post(
        f"/api/v1/sessions/{session_id}/realtime", content=OFFER, headers={**headers, **SDP}
    )
    assert realtime.hung_up == []
    ended = await client.post(f"/api/v1/sessions/{session_id}/end", json={}, headers=headers)
    assert ended.status_code == 200
    await asyncio.sleep(0.05)  # the provider is told in the background; no shutdown is helping here
    assert realtime.hung_up == ["rtc_test"] and app.state.reaper.pending() == []


async def test_a_session_that_ends_while_its_call_is_being_set_up_does_not_leave_the_call_open(
    app: FastAPI, client: httpx.AsyncClient, world: World, realtime: ScriptedRealtime
) -> None:
    entered, release = asyncio.Event(), asyncio.Event()
    connect = realtime.connect

    async def slow_connect(**kwargs):
        entered.set()
        await release.wait()
        return await connect(**kwargs)

    realtime.connect = slow_connect  # type: ignore[method-assign]
    session_id, headers = await widget(client, world)
    relay = asyncio.create_task(
        client.post(
            f"/api/v1/sessions/{session_id}/realtime", content=OFFER, headers={**headers, **SDP}
        )
    )
    await entered.wait()
    ended = await client.post(f"/api/v1/sessions/{session_id}/end", json={}, headers=headers)
    assert ended.status_code == 200 and realtime.hung_up == []  # no call was known yet
    release.set()
    assert (await relay).status_code == 201
    await asyncio.sleep(
        0.05
    )  # no shutdown is helping here: the relay itself must notice the session ended
    assert realtime.hung_up == ["rtc_test"] and app.state.reaper.pending() == []


async def test_deleting_the_session_hangs_its_call_up_at_once(
    app: FastAPI, client: httpx.AsyncClient, world: World, realtime: ScriptedRealtime
) -> None:
    session_id, headers = await widget(client, world)
    await client.post(
        f"/api/v1/sessions/{session_id}/realtime", content=OFFER, headers={**headers, **SDP}
    )
    assert app.state.reaper.pending() == [session_id]
    deleted = await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/sessions/{session_id}", headers=bearer(world.a.token)
    )
    assert deleted.status_code == 204, deleted.text
    await asyncio.sleep(0.05)  # no shutdown is helping here
    assert realtime.hung_up == ["rtc_test"] and app.state.reaper.pending() == []
