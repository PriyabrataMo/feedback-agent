"""
What one upload may weigh and what one session may store (docs/sdk-api.md, `upload-url` and `events`).

A presigned PUT carries no length of its own, so the SDK declares each chunk's size, the API checks it against
the chunk cap and the session's byte budget, and signs it into the URL: S3 then stores exactly that many bytes.
The replay segments the API receives itself count against a second budget. Both budgets are claimed with one
conditional update, so concurrent requests cannot overshoot them.
"""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from app_kit import (
    MemoryStorage,
    ScriptedRealtime,
    SignatureMismatch,
    api_client,
    bearer,
    sdk_headers,
)
from tenancy_kit import NOW, World, session_doc

from app.main import create_app
from app.routes import sdk
from app.sessions import SessionStore
from app.state import Services
from app.tenancy.limits import MEDIA_CHUNK_MAX_BYTES
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import OrgScope, ProjectScope
from app.tenancy.sdk_keys import SdkKeys

ORIGIN = "https://app.example.com"

# The real app, with the data plane's sqlite store built by `create_app`.
pytestmark = pytest.mark.blocking_data_plane


@pytest_asyncio.fixture
async def client(
    services: Services, realtime: ScriptedRealtime, storage: MemoryStorage
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    app.state.local_storage = storage  # the objects land in the fake, which can play S3's checks
    async with api_client(app) as http:
        yield http


async def started(client: httpx.AsyncClient, world: World) -> tuple[dict[str, str], str]:
    """A widget key from the dashboard and one session it started: the headers to use, and the id."""
    created = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects",
        json={"name": "Checkout", "allowedOrigins": [ORIGIN]},
        headers=bearer(world.a.token),
    )
    assert created.status_code == 201, created.text
    headers = sdk_headers(created.json()["keys"][0]["publicKey"], origin=ORIGIN)
    session = await client.post("/api/v1/sessions", json={}, headers=headers)
    assert session.status_code == 201, session.text
    return headers, session.json()["sessionId"]


def upload(client: httpx.AsyncClient, headers: dict[str, str], sid: str, **body: object):
    return client.post(f"/api/v1/sessions/{sid}/upload-url", json=body, headers=headers)


def events(client: httpx.AsyncClient, headers: dict[str, str], sid: str, seq: int, recorded: list):
    return client.post(
        f"/api/v1/sessions/{sid}/events", json={"seq": seq, "events": recorded}, headers=headers
    )


# --- one chunk: its size is declared, checked and signed -------------------------------------------


async def test_a_chunk_url_is_signed_for_the_size_the_sdk_declared(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    headers, sid = await started(client, world)
    sent = await upload(client, headers, sid, seq=0, contentType="video/webm;codecs=vp8", size=5)
    assert sent.status_code == 200, sent.text
    url = sent.json()["url"]
    assert storage.presigned[-1].content_length == 5

    for body in (b"", b"1234", b"123456", b"x" * 5_000_000):
        with pytest.raises(SignatureMismatch):
            await storage.browser_put(url, body, content_type="video/webm")
    assert storage.objects == {}  # none of those was stored
    await storage.browser_put(url, b"12345", content_type="video/webm")
    assert [len(body) for body, _ in storage.objects.values()] == [5]


@pytest.mark.parametrize(
    "size", [None, 0, -1, MEDIA_CHUNK_MAX_BYTES + 1, "10", 1.5, True, [1], {"n": 1}]
)
async def test_an_upload_url_needs_a_size_within_the_chunk_cap(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World, size: object
) -> None:
    headers, sid = await started(client, world)
    body: dict[str, object] = {"seq": 0} if size is None else {"seq": 0, "size": size}
    refused = await upload(client, headers, sid, **body)
    assert refused.status_code == 400 and refused.json() == {"error": "bad_size"}
    assert storage.presigned == []  # nothing was signed
    # Nothing was spent either: the cap itself is a size the session still takes.
    assert (
        await upload(client, headers, sid, seq=0, size=MEDIA_CHUNK_MAX_BYTES)
    ).status_code == 200
    assert (await upload(client, headers, sid, seq=1, size=1)).status_code == 200


# --- one session: a budget of bytes for video and for replay --------------------------------------


async def test_a_session_has_a_byte_budget_for_video(
    client: httpx.AsyncClient,
    storage: MemoryStorage,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sdk, "SESSION_MAX_MEDIA_BYTES", 10)
    headers, sid = await started(client, world)

    async def ask(seq: int, size: int) -> httpx.Response:
        return await upload(client, headers, sid, seq=seq, size=size)

    assert [(await ask(i, 4)).status_code for i in range(3)] == [200, 200, 429]
    over = await ask(3, 4)
    assert over.status_code == 429 and over.json() == {"error": "session_quota"}
    # A refusal spends nothing: two more bytes fit, exactly to the budget, and one more does not.
    assert (await ask(4, 2)).status_code == 200
    assert (await ask(5, 1)).status_code == 429
    assert len(storage.presigned) == 3
    assert (await world.raw["sessions"].find_one({"_id": sid}))["media_bytes"] == 10


async def test_the_byte_budget_is_claimed_atomically(
    client: httpx.AsyncClient,
    storage: MemoryStorage,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sdk, "SESSION_MAX_MEDIA_BYTES", 20)
    headers, sid = await started(client, world)
    answers = await asyncio.gather(
        *(upload(client, headers, sid, seq=i, size=4) for i in range(12))
    )
    assert sorted(a.status_code for a in answers) == [200] * 5 + [429] * 7
    assert (await world.raw["sessions"].find_one({"_id": sid}))["media_bytes"] == 20


async def test_a_session_has_a_byte_budget_for_replay(
    client: httpx.AsyncClient,
    storage: MemoryStorage,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sdk, "SESSION_MAX_EVENT_BYTES", 22)
    headers, sid = await started(client, world)
    # `{"t":1}` is 7 bytes as stored, two events and their newline are 15.
    assert (await events(client, headers, sid, 0, [{"t": 1}])).status_code == 200
    assert (await events(client, headers, sid, 1, [{"t": 2}, {"t": 3}])).status_code == 200
    over = await events(client, headers, sid, 2, [{"t": 4}])
    assert over.status_code == 429 and over.json() == {"error": "session_quota"}
    assert sum(len(body) for body, _ in storage.objects.values()) == 22
    assert (await world.raw["sessions"].find_one({"_id": sid}))["event_bytes"] == 22


async def test_only_json_objects_are_stored_as_replay_events(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    headers, sid = await started(client, world)
    recorded = [{"a": 1}, 5, "x", [1], None, {"b": 2}]
    assert (await events(client, headers, sid, 0, recorded)).status_code == 200
    [(key, (body, _))] = storage.objects.items()
    assert key.endswith("/events/000000.ndjson")
    assert (
        body == b'{"a":1}\n{"b":2}'
    )  # one object a line, so the dashboard can stream them as they are


# --- the counters behind the budgets ---------------------------------------------------------------


async def test_a_mongo_counter_adds_by_the_amount_and_never_passes_its_limit(world: World) -> None:
    a = world.a
    await world.raw["sessions"].insert_many(
        [session_doc(a.org_id, a.project_id, "ses_new", media_bytes=0)]
        + [session_doc(a.org_id, a.project_id, "ses_old")]  # from before the counter existed
    )
    store = MongoSessions(
        world.mongo, ProjectScope(a.org_id, a.project_id), NOW, 180, org=OrgScope(a.org_id)
    )
    assert [await store.count_up("ses_new", "media_bytes", 10, by=b) for b in (4, 4, 4)] == [
        True,
        True,
        False,
    ]
    assert await store.count_up("ses_new", "media_bytes", 10, by=2)  # exactly to the limit
    assert not await store.count_up("ses_new", "media_bytes", 10, by=1)
    assert (await world.raw["sessions"].find_one({"_id": "ses_new"}))["media_bytes"] == 10

    # A session started before the counter existed counts from zero instead of being refused.
    assert await store.count_up("ses_old", "media_bytes", 10, by=7)
    assert (await world.raw["sessions"].find_one({"_id": "ses_old"}))["media_bytes"] == 7
    # An amount over the whole limit can never fit, and counts nothing.
    assert not await store.count_up("ses_old", "event_bytes", 10, by=11)
    assert "event_bytes" not in await world.raw["sessions"].find_one({"_id": "ses_old"})
    with pytest.raises(ValueError):
        await store.count_up("ses_new", "nope", 10)


def test_the_sqlite_counter_does_the_same(tmp_path) -> None:
    store = SessionStore(str(tmp_path / "sessions.db"))
    store.create(
        id="ses_1",
        project_id="p",
        url="",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
        prefix="p/ses_1",
    )
    assert [store.count_up("ses_1", "media_bytes", 10, by=b) for b in (4, 4, 4)] == [
        True,
        True,
        False,
    ]
    assert store.count_up("ses_1", "media_bytes", 10, by=2)
    assert not store.count_up("ses_1", "media_bytes", 10, by=1)
    assert not store.count_up("ses_1", "event_bytes", 10, by=11)
    assert store.count_up("ses_1", "event_segments", 2) and store.count_up(
        "ses_1", "event_segments", 2
    )
    assert not store.count_up(
        "ses_1", "event_segments", 2
    )  # the old one-at-a-time use is unchanged
