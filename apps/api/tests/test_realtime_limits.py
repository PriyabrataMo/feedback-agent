"""
The one call a session gets, from the relay's side (app/routes/sdk.py `realtime_call`). Offers that race for it
open one call between them. A call the provider failed to open, or opened without an id to hang it up by, still
uses it, because a second offer is how a tampered page would open more. With no provider configured, the page is
given no relay and an offer sent anyway is refused.

test_realtime_cap.py covers the deadline, the reaper and who may open the call; this file covers the count.
"""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from app_kit import ScriptedRealtime, api_client
from fastapi import FastAPI
from tenancy_kit import World
from test_realtime_cap import OFFER, SDP, widget

from app.main import create_app
from app.realtime.mock import MockProvider
from app.state import Services
from app.tenancy.sdk_keys import SdkKeys

pytestmark = pytest.mark.blocking_data_plane


def _app(services: Services, realtime: object) -> FastAPI:
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    return app


@pytest_asyncio.fixture
async def app(services: Services, realtime: ScriptedRealtime) -> AsyncIterator[FastAPI]:
    app = _app(services, realtime)
    yield app
    await app.state.reaper.aclose()


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(app) as http:
        yield http


async def _calls_used(world: World, session_id: str) -> int:
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row is not None
    return row.get("realtime_calls", 0)


async def test_offers_that_race_open_one_call_between_them(
    app: FastAPI, client: httpx.AsyncClient, world: World, realtime: ScriptedRealtime
) -> None:
    session_id, headers = await widget(client, world)
    url = f"/api/v1/sessions/{session_id}/realtime"
    answers = await asyncio.gather(
        *(client.post(url, content=OFFER, headers={**headers, **SDP}) for _ in range(8))
    )
    assert sorted(answer.status_code for answer in answers) == [201] + [409] * 7
    assert all(
        answer.json() == {"error": "already_connected"}
        for answer in answers
        if answer.status_code == 409
    )
    assert realtime.offers == [OFFER]  # the provider heard one offer
    assert app.state.reaper.pending() == [session_id]
    assert await _calls_used(world, session_id) == 1  # a refused offer counts nothing


@pytest.mark.parametrize("how", ["the provider failed", "no call id"])
async def test_a_call_that_did_not_open_still_uses_the_sessions_one_call(
    app: FastAPI, client: httpx.AsyncClient, world: World, realtime: ScriptedRealtime, how: str
) -> None:
    session_id, headers = await widget(client, world)
    url = f"/api/v1/sessions/{session_id}/realtime"
    if how == "the provider failed":
        realtime.fail_next(on="connect")
    else:
        realtime.call_id = None
    failed = await client.post(url, content=OFFER, headers={**headers, **SDP})
    assert failed.status_code == 502 and failed.json() == {"error": "realtime_unavailable"}
    realtime.call_id = "rtc_test"  # the provider is well again
    again = await client.post(url, content=OFFER, headers={**headers, **SDP})
    assert again.status_code == 409 and again.json() == {"error": "already_connected"}
    assert realtime.offers == ([] if how == "the provider failed" else [OFFER])
    assert app.state.reaper.pending() == []  # nothing to hang up: no call was handed over
    assert await _calls_used(world, session_id) == 1


async def test_with_no_provider_the_page_gets_no_relay_and_an_offer_is_refused(
    services: Services, world: World
) -> None:
    app = _app(services, MockProvider())
    try:
        async with api_client(app) as client:
            session_id, headers = await widget(client, world)
            row = await world.raw["sessions"].find_one({"_id": session_id})
            assert row is not None and row["realtime_provider"] == "mock"
            offered = await client.post(
                f"/api/v1/sessions/{session_id}/realtime",
                content=OFFER,
                headers={**headers, **SDP},
            )
            assert offered.status_code == 502
            assert offered.json() == {"error": "realtime_unavailable"}
            assert app.state.reaper.pending() == []
    finally:
        await app.state.reaper.aclose()


async def test_the_mock_provider_hands_the_page_no_relay_and_hangs_up_nothing() -> None:
    mock = MockProvider()
    session = await mock.create_client_session(instructions="be brief", session_id="ses_1")
    assert (session.provider, session.connect_url, session.client_secret) == ("mock", "", "")
    assert session.to_api()["connectUrl"] == ""  # the widget then greets with speechSynthesis
    with pytest.raises(RuntimeError):
        await mock.connect(instructions="be brief", offer_sdp=OFFER)
    assert await mock.hang_up("rtc_anything") is None
