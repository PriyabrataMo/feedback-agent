"""
`/end` with hostile numbers and URLs, through the real app on the platform's MongoDB store.

JSON has no integer limit and MongoDB has a 64-bit one. A widget, a modified SDK or a script that sends a number
past 2^63 must still end its session (the report is the whole point of the session); the number is just not kept.
"""

import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import ScriptedRealtime, api_client, sdk_headers
from tenancy_kit import World

from app.main import create_app
from app.state import Services
from app.tenancy.sdk_keys import SdkKeys

pytestmark = pytest.mark.blocking_data_plane


@pytest_asyncio.fixture
async def client(
    services: Services, realtime: ScriptedRealtime
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    async with api_client(app) as http:
        yield http


async def _started(client: httpx.AsyncClient, world: World) -> str:
    started = await client.post(
        "/api/v1/sessions",
        json={"url": f"{world.a.origin}/cart"},
        headers=sdk_headers(world.a.public_key, origin=world.a.origin),
    )
    assert started.status_code == 201, started.text
    return started.json()["sessionId"]


@pytest.mark.parametrize("huge", [2**63, 2**64, -(2**63) - 1, 10**30, 10**400])
async def test_a_number_too_big_to_store_does_not_stop_the_session_ending(
    client: httpx.AsyncClient, world: World, huge: int
) -> None:
    session_id = await _started(client, world)
    body: dict[str, Any] = {
        "transcript": [{"role": "user", "text": "The pay button does nothing", "at": huge}],
        "usage": {"tokens": {"input": huge, "output": 12}, "seconds": 3.5},
        "context": {
            "consoleLogs": [{"level": "error", "message": "boom", "at": huge}],
            "networkRequests": [
                {"type": "fetch", "url": f"{world.a.origin}/api", "status": 500, "at": huge}
            ],
            "clicks": [{"selector": "button#pay", "text": "Pay", "at": huge}],
            "navigations": [{"url": f"{world.a.origin}/cart", "from": "", "at": huge}],
        },
    }
    ended = await client.post(
        f"/api/v1/sessions/{session_id}/end",
        json=body,
        headers=sdk_headers(world.a.public_key, origin=world.a.origin),
    )
    assert ended.status_code == 200, ended.text
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["status"] == "ended"
    assert row["transcript"] == [{"role": "user", "text": "The pay button does nothing", "at": 0}]
    assert row["usage"] == {"tokens": {"output": 12}, "seconds": 3.5}
    context = row["context"]
    assert [e["at"] for e in context["consoleLogs"]] == [0]
    assert [e["at"] for e in context["networkRequests"]] == [0]
    assert context["failedRequests"][0]["status"] == 500
    assert [c["at"] for c in context["clicks"]] == [0]
    assert [n["at"] for n in context["navigations"]] == [0]


async def test_network_urls_are_stored_without_credentials_or_card_numbers(
    client: httpx.AsyncClient, world: World
) -> None:
    session_id = await _started(client, world)
    sent = [
        "https://user:hunter2@api.example/v1/me?token=abc#frag",
        "https://api.example/cards/4111111111111111/charge",
    ]
    ended = await client.post(
        f"/api/v1/sessions/{session_id}/end",
        json={
            "transcript": [{"role": "user", "text": "Paying fails", "at": 1}],
            "context": {
                "networkRequests": [
                    {"type": "fetch", "url": url, "status": 402, "at": 1} for url in sent
                ]
            },
        },
        headers=sdk_headers(world.a.public_key, origin=world.a.origin),
    )
    assert ended.status_code == 200, ended.text
    row = await world.raw["sessions"].find_one({"_id": session_id})
    urls = [entry["url"] for entry in row["context"]["networkRequests"]]
    assert urls == [
        "https://api.example/v1/me",
        "https://api.example/cards/[REDACTED]/charge",
    ]
    assert urls == [entry["url"] for entry in row["context"]["failedRequests"]]


async def test_a_usage_key_mongodb_cannot_store_does_not_stop_the_session_ending(
    client: httpx.AsyncClient, world: World
) -> None:
    """BSON keys cannot hold a NUL byte; usage keys come from the client, so one must not fail the write."""
    session_id = await _started(client, world)
    ended = await client.post(
        f"/api/v1/sessions/{session_id}/end",
        json={
            "transcript": [{"role": "user", "text": "Paying fails", "at": 1}],
            "usage": {"in\x00put": 5, "\x00": 1, "nested": {"\x00deep": 2, "ok": 3}, "seconds": 4},
        },
        headers=sdk_headers(world.a.public_key, origin=world.a.origin),
    )
    assert ended.status_code == 200, ended.text
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["status"] == "ended"
    assert row["usage"] == {"input": 5, "nested": {"deep": 2, "ok": 3}, "seconds": 4}


@pytest.mark.parametrize("lead", [1, 8, 18])
async def test_a_transcript_line_cut_through_a_card_number_keeps_none_of_its_digits(
    client: httpx.AsyncClient, world: World, lead: int
) -> None:
    """A line is kept to 4000 characters; a card number that bound cuts through is still redacted."""
    session_id = await _started(client, world)
    text = "x" * (4000 - lead) + "4111 1111 1111 1111 was declined"
    ended = await client.post(
        f"/api/v1/sessions/{session_id}/end",
        json={"transcript": [{"role": "user", "text": text, "at": 1}]},
        headers=sdk_headers(world.a.public_key, origin=world.a.origin),
    )
    assert ended.status_code == 200, ended.text
    row = await world.raw["sessions"].find_one({"_id": session_id})
    [line] = row["transcript"]
    assert len(line["text"]) <= 4000
    assert not re.search(r"\d", line["text"]), line["text"][-30:]


async def test_a_full_report_from_a_page_in_japanese_still_ends_the_session(
    client: httpx.AsyncClient, world: World
) -> None:
    """Everything the widget may send at its own caps (packages/sdk/src/context.ts), 3 bytes a character: over
    256 KB. The report is the point of the session, so `/end` must take it rather than answer 413."""
    session_id = await _started(client, world)
    log = {"level": "error", "message": "日" * 1000, "at": 1}
    request = {"type": "fetch", "url": f"{world.a.origin}/{'a' * 280}", "status": 500, "at": 1}
    body = {
        "transcript": [
            {"role": "user", "text": "支払いボタンが動かない" * 20, "at": n} for n in range(200)
        ],
        "context": {
            "consoleLogs": [log] * 100,
            "consoleErrors": [log] * 50,
            "networkRequests": [request] * 100,
            "failedRequests": [request] * 50,
        },
    }
    ended = await client.post(
        f"/api/v1/sessions/{session_id}/end",
        json=body,
        headers=sdk_headers(world.a.public_key, origin=world.a.origin),
    )
    assert ended.status_code == 200, ended.text
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["status"] == "ended"
