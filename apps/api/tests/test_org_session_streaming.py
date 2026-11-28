"""
A recording leaves the API in pieces (app/routes/org_sessions.py). Video is laid out from its stored chunks and
read from storage one byte range at a time, so a long session never sits in memory (the API container has 400 MB);
replay events are written out one segment at a time. `MemoryStorage` keeps what it was asked for, so these tests
show how the bytes were read as well as what came back.
"""

import json
from collections.abc import AsyncIterator
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from app_kit import MemoryStorage, api_client, assert_error, bearer, make_platform_app
from tenancy_kit import World

from app.routes.org_sessions import events_of, media_of
from app.state import Services
from app.tenancy.recordings import session_of

C0, C1, C2 = b"0123456789", b"ABCDEFGHIJ", b"klmno"
WHOLE = C0 + C1 + C2


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def prefix(world: World) -> str:
    return f"{world.a.org_id}/{world.a.project_id}/{world.a.session_ids[1]}"


def route(world: World, kind: str) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/sessions/{world.a.session_ids[1]}/{kind}"


def recording(world: World, storage: MemoryStorage, ext: str = "webm") -> list[str]:
    keys = [f"{prefix(world)}/media/{n:06d}.{ext}" for n in range(3)]
    for key, chunk in zip(keys, (C0, C1, C2), strict=True):
        storage.objects[key] = (chunk, f"video/{ext}")
    return keys


async def get(client: httpx.AsyncClient, world: World, kind: str, **headers: str):
    return await client.get(route(world, kind), headers={**bearer(world.a.token), **headers})


# --- video ----------------------------------------------------------------------------------------


async def test_a_range_across_chunks_reads_only_the_bytes_it_covers(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    k0, k1, k2 = recording(world, storage)
    storage.piece = 3  # each chunk's range comes back in several pieces

    answer = await get(client, world, "media", range="bytes=8-23")
    assert answer.status_code == 206 and answer.content == WHOLE[8:24]
    assert answer.headers["content-range"] == "bytes 8-23/25"
    assert answer.headers["content-length"] == "16" and answer.headers["accept-ranges"] == "bytes"
    assert answer.headers["content-type"] == "video/webm"
    assert answer.headers["cache-control"] == "no-store"
    # Two bytes of the first chunk, all of the second, four of the last; no object was fetched whole.
    assert storage.reads == [(k0, 8, 9), (k1, 0, 9), (k2, 0, 3)]
    assert storage.gets == []


@pytest.mark.parametrize(
    ("header", "expected", "reads"),
    [
        ("bytes=-7", WHOLE[18:], [(1, 8, 9), (2, 0, 4)]),  # the last seven bytes
        ("bytes=12-", WHOLE[12:], [(1, 2, 9), (2, 0, 4)]),  # from one byte to the end
        ("bytes=11-13", WHOLE[11:14], [(1, 1, 3)]),  # inside one chunk: the others are not touched
        ("bytes=0-0", WHOLE[:1], [(0, 0, 0)]),
        ("bytes=24-24", WHOLE[24:], [(2, 4, 4)]),  # the last byte
        ("bytes=20-999", WHOLE[20:], [(2, 0, 4)]),  # an end past the file is cut to it
    ],
)
async def test_other_ranges(
    client: httpx.AsyncClient,
    storage: MemoryStorage,
    world: World,
    header: str,
    expected: bytes,
    reads: list[tuple[int, int, int]],
) -> None:
    keys = recording(world, storage)
    answer = await get(client, world, "media", range=header)
    assert answer.status_code == 206 and answer.content == expected
    assert storage.reads == [(keys[n], start, end) for n, start, end in reads]


async def test_the_whole_recording_is_read_chunk_by_chunk(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    keys = recording(world, storage)
    storage.piece = 4
    answer = await get(client, world, "media")
    assert answer.status_code == 200 and answer.content == WHOLE
    assert answer.headers["content-length"] == "25" and "content-range" not in answer.headers
    assert storage.reads == [(keys[0], 0, 9), (keys[1], 0, 9), (keys[2], 0, 4)]
    assert storage.gets == []


@pytest.mark.parametrize("header", ["bytes=99-", "bytes=25-", "bytes=-0", "bytes=5-2"])
async def test_a_range_outside_the_recording_is_416_and_reads_nothing(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World, header: str
) -> None:
    recording(world, storage)
    answer = await get(client, world, "media", range=header)
    assert answer.status_code == 416 and answer.headers["content-range"] == "bytes */25"
    assert storage.reads == [] and storage.gets == []


async def test_a_header_that_is_not_a_single_range_gets_the_whole_recording(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    recording(world, storage)
    for header in ("bytes=0-1,5-6", "items=0-1", "bytes=abc-"):
        answer = await get(client, world, "media", range=header)
        assert answer.status_code == 200 and answer.content == WHOLE, header


async def test_the_media_type_follows_the_stored_extension(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    recording(world, storage, ext="mp4")
    answer = await get(client, world, "media")
    assert answer.headers["content-type"] == "video/mp4" and answer.content == WHOLE


async def test_a_session_with_no_recording_is_not_found(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    assert_error(await get(client, world, "media"), 404, "not_found")


async def test_a_stranger_reads_neither_video_nor_replay(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    recording(world, storage)
    for kind in ("media", "events"):
        stranger = await client.get(route(world, kind), headers=bearer(world.b.token))
        assert_error(stranger, 404, "not_found")
        assert_error(await client.get(route(world, kind)), 401, "unauthenticated")


def a_request(services: Services, storage: MemoryStorage, **headers: str) -> SimpleNamespace:
    state = SimpleNamespace(local_storage=storage, settings=services.settings)
    return SimpleNamespace(app=SimpleNamespace(state=state), headers=headers)


async def session_row(world: World):
    return session_of(await world.raw["sessions"].find_one({"_id": world.a.session_ids[1]}))


async def test_the_video_is_read_as_the_client_takes_it(
    services: Services, storage: MemoryStorage, world: World
) -> None:
    keys = recording(world, storage)
    storage.piece = 4
    response = await media_of(a_request(services, storage), await session_row(world))
    assert storage.reads == []  # an answer has been built, and no byte has been read yet
    stream = response.body_iterator  # type: ignore[attr-defined]
    assert await anext(stream) == WHOLE[:4]
    assert storage.reads == [(keys[0], 0, 9)]  # only the first chunk is open
    await stream.aclose()  # the client went away: the rest is never read
    assert storage.reads == [(keys[0], 0, 9)] and storage.gets == []


# --- replay ---------------------------------------------------------------------------------------


def segment(world: World, storage: MemoryStorage, seq: int, body: bytes) -> str:
    key = f"{prefix(world)}/events/{seq:06d}.ndjson"
    storage.objects[key] = (body, "application/x-ndjson")
    return key


async def test_events_are_one_json_array_in_segment_order_without_the_bad_lines(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World
) -> None:
    segment(world, storage, 1, b'{"type":3,"timestamp":3}\n{"type":3,"timestamp":4}')
    segment(
        world, storage, 0, b'{"type":4,"timestamp":1}\nnot json\n\n[1,2]\n{"type":2,"timestamp":2}'
    )
    segment(world, storage, 2, b'\n{"x":NaN}\n"just a string"\n{"type":3,"timestamp":5}\n')
    answer = await get(client, world, "events")
    assert answer.status_code == 200
    assert answer.headers["content-type"] == "application/json"
    assert answer.headers["cache-control"] == "no-store"
    assert [e["timestamp"] for e in answer.json()] == [1, 2, 3, 4, 5]
    assert answer.json()[0] == {"type": 4, "timestamp": 1}


@pytest.mark.parametrize("none", [{}, {"empty": b""}, {"only junk": b"nope\n\n[1]\n"}])
async def test_no_events_is_an_empty_array(
    client: httpx.AsyncClient, storage: MemoryStorage, world: World, none: dict[str, bytes]
) -> None:
    for seq, body in enumerate(none.values()):
        segment(world, storage, seq, body)
    answer = await get(client, world, "events")
    assert answer.status_code == 200 and answer.content == b"[]"


async def test_events_are_written_a_segment_at_a_time(
    services: Services, storage: MemoryStorage, world: World
) -> None:
    k0 = segment(world, storage, 0, b'{"n":0}\n{"n":1}')
    k1 = segment(world, storage, 1, b'{"n":2}')
    k2 = segment(world, storage, 2, b'{"n":3}')
    response = await events_of(a_request(services, storage), await session_row(world))
    stream = response.body_iterator  # type: ignore[attr-defined]
    assert storage.gets == []  # nothing is read before the client asks for it
    assert await anext(stream) == b"["
    assert await anext(stream) == b'{"n":0},{"n":1}' and storage.gets == [k0]
    assert await anext(stream) == b',{"n":2}' and storage.gets == [k0, k1]
    await stream.aclose()  # the reader stopped: the last segment is never fetched
    assert k2 not in storage.gets
    streamed = [
        chunk
        async for chunk in (
            await events_of(a_request(services, storage), await session_row(world))
        ).body_iterator
    ]  # type: ignore[attr-defined]
    assert json.loads(b"".join(streamed)) == [{"n": 0}, {"n": 1}, {"n": 2}, {"n": 3}]
