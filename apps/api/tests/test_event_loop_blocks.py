"""
Nothing on a main path holds the event loop for more than 100 ms (tests/loop_guard.py): one request that does
that stalls every other request the process is serving. Replay events are the heavy part: a segment can be a
megabyte of tiny events, and parsing or re-encoding them runs in the CPU threads (app/cpu.py).
"""

import asyncio
import gzip
import json
import time
from collections.abc import AsyncIterator, Awaitable
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import MemoryStorage, ScriptedRealtime, api_client, bearer, sdk_headers
from loop_guard import loop_never_blocks
from tenancy_kit import NOW, World

from app.main import create_app
from app.state import Services
from app.tenancy import finalize
from app.tenancy.jobs import finalize_job
from app.tenancy.sdk_keys import SdkKeys

TINY = 330_000  # empty events in about a megabyte: the most a segment can hold


@pytest_asyncio.fixture
async def client(
    services: Services, realtime: ScriptedRealtime, storage: MemoryStorage
) -> AsyncIterator[httpx.AsyncClient]:
    # Built in a thread: create_app opens the data plane's sqlite file and folders.
    app = await asyncio.to_thread(create_app, services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    app.state.local_storage = storage
    async with api_client(app) as http:
        yield http


async def started(client: httpx.AsyncClient, world: World) -> tuple[dict[str, str], str]:
    headers = sdk_headers(world.a.public_key, origin=world.a.origin)
    answer = await client.post(
        "/api/v1/sessions", json={"url": f"{world.a.origin}/cart"}, headers=headers
    )
    assert answer.status_code == 201, answer.text
    return headers, answer.json()["sessionId"]


async def warm(client: httpx.AsyncClient, world: World) -> None:
    """FastAPI analyses each route's dependencies on the app's first request: that is start-up, not a request."""
    await client.get(f"/api/v1/orgs/{world.a.org_id}/sessions", headers=bearer(world.a.token))
    await client.get("/healthz")


def replay(world: World, session_id: str) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/sessions/{session_id}/events"


async def test_a_session_from_start_to_playback(
    client: httpx.AsyncClient, world: World, services: Services
) -> None:
    await warm(client, world)
    async with loop_never_blocks():
        headers, sid = await started(client, world)
        url = await client.post(
            f"/api/v1/sessions/{sid}/upload-url", json={"seq": 0, "size": 6}, headers=headers
        )
        assert url.status_code == 200, url.text
        events = [{"type": 3, "timestamp": n, "data": {"x": n}} for n in range(2000)]
        sent = await client.post(
            f"/api/v1/sessions/{sid}/events", json={"seq": 0, "events": events}, headers=headers
        )
        assert sent.status_code == 200, sent.text
        ended = await client.post(f"/api/v1/sessions/{sid}/end", json={}, headers=headers)
        assert ended.status_code == 200, ended.text
        back = await client.get(replay(world, sid), headers=bearer(world.a.token))
        assert back.status_code == 200 and len(back.json()) == 2000
        job = {**finalize_job(sid, NOW), "org_id": world.a.org_id, "project_id": world.a.project_id}
        assert await finalize.run(services, job)


async def test_a_megabyte_of_tiny_events_is_taken_in_without_blocking(
    client: httpx.AsyncClient, world: World, storage: MemoryStorage
) -> None:
    await warm(client, world)
    headers, sid = await started(client, world)
    body = b'{"seq":0,"events":[' + b",".join([b"{}"] * TINY) + b"]}"
    async with loop_never_blocks():
        sent = await client.post(f"/api/v1/sessions/{sid}/events", content=body, headers=headers)
    assert sent.status_code == 200, sent.text
    [(stored, _)] = [v for k, v in storage.objects.items() if k.endswith("/events/000000.ndjson")]
    assert stored.count(b"\n") == TINY - 1


async def test_a_megabyte_of_tiny_events_is_played_back_without_blocking(
    client: httpx.AsyncClient, world: World, storage: MemoryStorage
) -> None:
    await warm(client, world)
    sid = world.a.session_ids[1]
    key = f"{world.a.org_id}/{world.a.project_id}/{sid}/events/000000.ndjson"
    storage.objects[key] = (b"\n".join([b"{}"] * TINY), "application/x-ndjson")
    async with loop_never_blocks():
        back = await client.get(replay(world, sid), headers=bearer(world.a.token))
    assert back.status_code == 200 and back.content.count(b"{}") == TINY


async def test_a_megabyte_of_tiny_events_is_compacted_without_blocking(
    world: World, services: Services, storage: MemoryStorage
) -> None:
    sid = world.a.session_ids[1]
    prefix = f"{world.a.org_id}/{world.a.project_id}/{sid}"
    storage.objects[f"{prefix}/events/000000.ndjson"] = (b"\n".join([b"{}"] * TINY), "text/plain")
    job = {**finalize_job(sid, NOW), "org_id": world.a.org_id, "project_id": world.a.project_id}
    async with loop_never_blocks():
        assert await finalize.run(services, job)
    packed, _ = storage.objects[f"{prefix}/final/events.json.gz"]
    assert len(json.loads(gzip.decompress(packed))) == TINY


def test_the_guard_catches_a_blocked_loop() -> None:
    async def blocks() -> None:
        async with loop_never_blocks():
            await asyncio.sleep(0)
            time.sleep(0.15)  # noqa: ASYNC251
            await asyncio.sleep(0)

    with pytest.raises(AssertionError, match="the event loop was blocked"):
        asyncio.run(blocks())


async def test_a_failed_session_list_does_not_leave_its_count_running(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.db import Unavailable
    from app.db.scoped import ScopedCollection
    from app.routes import org_sessions

    counting = asyncio.Event()
    stopped = asyncio.Event()

    async def count_forever(_seconds: float, read: Awaitable[int]) -> int | None:
        read.close()  # type: ignore[attr-defined]
        counting.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()
        return None

    find = ScopedCollection.find

    async def refuse(self: ScopedCollection, *args: Any, **kwargs: Any) -> Any:
        if self.name != "sessions":
            return await find(self, *args, **kwargs)
        await counting.wait()
        raise Unavailable("MongoDB is not answering")

    monkeypatch.setattr(org_sessions, "_within", count_forever)
    monkeypatch.setattr(ScopedCollection, "find", refuse)
    async with asyncio.timeout(5):
        answer = await client.get(
            f"/api/v1/orgs/{world.a.org_id}/sessions", headers=bearer(world.a.token)
        )
        assert answer.status_code == 503
    async with asyncio.timeout(1):
        await stopped.wait()
