"""
Finalising a recording (app/tenancy/finalize.py) and playing it back: the job that turns a finished session's
video chunks and replay segments into two objects, the transaction that queues it, the worker that runs it, and
what the dashboard then reads (one object in ranges, or a short-lived signed link to it).
"""

import asyncio
import gzip
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import boto3
import httpx
import pytest
import pytest_asyncio
from app_kit import MemoryStorage, api_client, bearer, make_platform_app, services_for
from moto import mock_aws
from tenancy_kit import NOW, ManualClock, World

from app.integrations.worker import DeliveryWorker
from app.routes.org_sessions import LINK_SECONDS, detail_of, events_of, media_of
from app.state import Services
from app.storage import S3Storage
from app.tenancy import finalize
from app.tenancy.jobs import FINALIZE_DELAY, JobError, finalize_job
from app.tenancy.recordings import MongoSessions, session_of
from app.tenancy.scope import ProjectScope

BUCKET = "finalize-test-bucket"
CHUNKS = [b"AAAA", b"BBBBBB", b"CC"]
WHOLE = b"".join(CHUNKS)
EVENT = [{"type": 4, "timestamp": 1}, {"type": 2, "timestamp": 2}, {"type": 3, "timestamp": 3}]


def line(event: dict[str, Any]) -> bytes:
    return json.dumps(event, separators=(",", ":")).encode()


# Two segments: a torn line and a stray array in them are skipped, so the replay cannot be broken by either.
SEGMENTS = [
    line(EVENT[0]) + b"\n" + b'{"type": ' + b"\n" + line(EVENT[1]),
    b"[1,2]\n" + line(EVENT[2]),
]


class Recording:
    """A session of tenant alpha with its chunks and segments in storage, and a job to finalise it."""

    def __init__(self, world: World, storage: MemoryStorage, session_id: str | None = None) -> None:
        self.world, self.storage = world, storage
        self.a = world.a
        self.id = session_id or world.a.session_ids[1]  # an ended session
        self.prefix = f"{self.a.org_id}/{self.a.project_id}/{self.id}"

    def put(self, chunks: list[bytes] = CHUNKS, segments: list[bytes] = SEGMENTS) -> "Recording":
        for i, body in enumerate(chunks):
            self.storage.objects[f"{self.prefix}/media/{i:06d}.webm"] = (body, "video/webm")
        for i, body in enumerate(segments):
            self.storage.objects[f"{self.prefix}/events/{i:06d}.ndjson"] = (body, "text/plain")
        return self

    @property
    def job(self) -> dict[str, Any]:
        return {
            **finalize_job(self.id, NOW),
            "org_id": self.a.org_id,
            "project_id": self.a.project_id,
        }

    @property
    def media_key(self) -> str:
        return f"{self.prefix}/final/media.webm"

    @property
    def events_key(self) -> str:
        return f"{self.prefix}/final/events.json.gz"

    def sources(self) -> list[str]:
        mine = (f"{self.prefix}/media/", f"{self.prefix}/events/")
        return [k for k in self.storage.objects if k.startswith(mine)]

    async def row(self) -> dict[str, Any]:
        found = await self.world.raw["sessions"].find_one({"_id": self.id})
        assert found is not None
        return found


@pytest_asyncio.fixture
async def rec(world: World, storage: MemoryStorage) -> Recording:
    return Recording(world, storage).put()


# --- the job ---------------------------------------------------------------------------------------------


async def test_the_chunks_are_laid_end_to_end_and_the_segments_become_one_gzip_array(
    services: Services, rec: Recording, storage: MemoryStorage, world: World
) -> None:
    neighbour = Recording(world, storage, world.a.session_ids[2]).put()
    bravo = Recording(world, storage, world.b.session_ids[1])
    bravo.prefix = f"{world.b.org_id}/{world.b.project_id}/{bravo.id}"
    bravo.put()
    before = {k: v for k, v in storage.objects.items() if not k.startswith(rec.prefix)}

    assert await finalize.run(services, rec.job) is True

    assert storage.objects[rec.media_key] == (WHOLE, "video/webm")
    body, content_type = storage.objects[rec.events_key]
    assert content_type == "application/json" and storage.encodings[rec.events_key] == "gzip"
    assert (
        json.loads(gzip.decompress(body)) == EVENT
    )  # in order; the torn line and the array are gone
    final = (await rec.row())["final"]
    assert final["at"] == NOW
    assert final["media"] == {"key": rec.media_key, "bytes": 12, "type": "video/webm", "chunks": 3}
    assert final["events"] == {
        "key": rec.events_key,
        "bytes": len(body),
        "events": 3,
        "segments": 2,
    }
    assert len(rec.sources()) == 5  # the originals stay: the previous build still reads them
    # nothing else moved: not another session of the project, not another organisation
    assert {k: v for k, v in storage.objects.items() if not k.startswith(rec.prefix)} == before
    assert len(neighbour.sources()) == 5 and len(bravo.sources()) == 5


@pytest.mark.parametrize("drops", [False, True])
async def test_the_originals_are_deleted_only_when_the_setting_says_so(
    services: Services, rec: Recording, storage: MemoryStorage, drops: bool
) -> None:
    configured = replace(
        services, settings=replace(services.settings, finalize_drops_sources=drops)
    )
    assert await finalize.run(configured, rec.job)
    assert (len(rec.sources()), rec.media_key in storage.objects) == (0 if drops else 5, True)
    # either way the dashboard plays the finalised objects, and counts what it was made from
    detail = await detail_of(request(services, storage), session_of(await rec.row()))
    assert (detail["mediaChunks"], detail["replaySegments"]) == (3, 2)


async def test_a_session_with_only_video_only_events_or_nothing_still_finalises(
    services: Services, world: World, storage: MemoryStorage
) -> None:
    only_video = Recording(world, storage, world.a.session_ids[1]).put(segments=[])
    assert await finalize.run(services, only_video.job)
    assert (await only_video.row())["final"]["events"] is None
    assert only_video.events_key not in storage.objects

    only_events = Recording(world, storage, world.a.session_ids[2]).put(chunks=[])
    assert await finalize.run(services, only_events.job)
    assert (await only_events.row())["final"]["media"] is None
    assert only_events.media_key not in storage.objects

    nothing = Recording(world, storage, world.a.session2_id)  # a session of the other project
    nothing.prefix = f"{world.a.org_id}/{world.a.project2_id}/{nothing.id}"
    await world.raw["sessions"].update_one({"_id": nothing.id}, {"$set": {"status": "abandoned"}})
    job = {**nothing.job, "project_id": world.a.project2_id}
    assert await finalize.run(services, job)
    final = (await nothing.row())["final"]
    assert (final["media"], final["events"]) == (None, None)


async def test_an_empty_chunk_is_left_out_not_read(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    storage.objects[f"{rec.prefix}/media/000009.webm"] = (b"", "video/webm")
    assert await finalize.run(services, rec.job)
    assert storage.objects[rec.media_key][0] == WHOLE
    assert (await rec.row())["final"]["media"]["chunks"] == 3


async def test_a_rerun_after_a_crash_between_recording_and_deleting_only_deletes(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    final = {"at": NOW, "media": None, "events": None}
    await rec.world.raw["sessions"].update_one({"_id": rec.id}, {"$set": {"final": final}})
    dropping = replace(services, settings=replace(services.settings, finalize_drops_sources=True))
    assert await finalize.run(dropping, rec.job)
    assert rec.sources() == []  # the leftovers went
    assert rec.media_key not in storage.objects  # and nothing was stitched again
    assert (await rec.row())["final"] == final


async def test_running_it_twice_writes_the_same_objects(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    await finalize.run(services, rec.job)
    first = dict(storage.objects)
    await rec.world.raw["sessions"].update_one({"_id": rec.id}, {"$unset": {"final": ""}})
    rec.put()
    await finalize.run(services, rec.job)
    assert storage.objects == first


async def test_a_session_still_recording_is_tried_again_not_finalised(
    services: Services, world: World, storage: MemoryStorage
) -> None:
    live = Recording(world, storage, world.a.session_ids[0]).put()  # active
    with pytest.raises(JobError) as caught:
        await finalize.run(services, live.job)
    assert caught.value.retryable
    assert live.media_key not in storage.objects and len(live.sources()) == 5
    assert "final" not in await live.row()


async def test_a_session_deleted_since_leaves_nothing_to_do(
    services: Services, world: World, storage: MemoryStorage
) -> None:
    gone = Recording(world, storage, "ses_alpha_gone")
    assert await finalize.run(services, gone.job) is True


async def test_a_chunk_that_changes_while_it_is_read_fails_the_job(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    real = storage.read_range

    async def short(key: str, start: int, end: int) -> AsyncIterator[bytes]:
        async for piece in real(key, start, end - 1 if end > start else end):
            yield piece

    storage.read_range = short  # type: ignore[method-assign]
    with pytest.raises(JobError):
        await finalize.run(services, rec.job)
    assert rec.media_key not in storage.objects and len(rec.sources()) == 5


# --- queued with the end of the session, run by the worker ---------------------------------------------


def store(services: Services, world: World) -> MongoSessions:
    scope = ProjectScope(world.a.org_id, world.a.project_id)
    return MongoSessions(services.mongo, scope, services.clock.now(), 180)


async def test_ending_a_session_queues_its_finalize_job_in_the_same_transaction(
    services: Services, world: World
) -> None:
    live = world.a.session_ids[0]
    assert await store(services, world).end(live, transcript=[], context=None, usage=None)
    jobs = await world.raw["jobs"].find({}).to_list(None)
    assert len(jobs) == 1
    job = jobs[0]
    assert (job["kind"], job["key"], job["session_id"], job["status"]) == (
        "finalize",
        f"finalize:{live}",
        live,
        "pending",
    )
    assert (job["org_id"], job["project_id"]) == (world.a.org_id, world.a.project_id)
    assert job["next_attempt_at"] == NOW + FINALIZE_DELAY  # once no upload link can still be open
    # ending again changes nothing, so there is still one job
    assert not await store(services, world).end(live, transcript=[], context=None, usage=None)
    assert await world.raw["jobs"].count_documents({}) == 1


async def test_a_session_that_could_not_end_queues_nothing(
    services: Services, world: World
) -> None:
    done = world.a.session_ids[1]  # already ended
    assert not await store(services, world).end(done, transcript=[], context=None, usage=None)
    assert await world.raw["jobs"].count_documents({}) == 0


async def test_the_worker_finalises_the_recording_once_the_job_is_due(
    services: Services, world: World, storage: MemoryStorage, clock: ManualClock
) -> None:
    live = world.a.session_ids[0]
    rec = Recording(world, storage, live).put()
    await store(services, world).end(live, transcript=[], context=None, usage=None)
    transport = httpx.MockTransport(lambda _request: httpx.Response(500))
    worker = DeliveryWorker(services, client=httpx.AsyncClient(transport=transport), owner="w1")

    assert not await worker.run_once()  # a chunk's upload link may still be open: not yet
    clock.advance(minutes=5, seconds=1)
    assert await worker.run_once()
    job = await world.raw["jobs"].find_one({"session_id": live})
    assert job is not None and job["status"] == "succeeded" and job["done_at"] == clock.now()
    assert storage.objects[rec.media_key][0] == WHOLE and len(rec.sources()) == 5
    assert not await worker.run_once()


# --- playback --------------------------------------------------------------------------------------------


def request(services: Services, storage: MemoryStorage, **settings: Any) -> SimpleNamespace:
    state = SimpleNamespace(local_storage=storage, settings=replace(services.settings, **settings))
    return SimpleNamespace(app=SimpleNamespace(state=state), headers={})


async def finalised(services: Services, rec: Recording):
    await finalize.run(services, rec.job)
    return session_of(await rec.row())


async def test_a_finalised_recording_is_read_from_its_one_object_in_ranges(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    session = await finalised(services, rec)
    storage.lists.clear()
    storage.reads.clear()  # the stitching read the chunks; playback must not
    req = request(services, storage)
    req.headers = {"range": "bytes=2-5"}
    response = await media_of(req, session)
    body = b"".join([piece async for piece in response.body_iterator])  # type: ignore[attr-defined]
    assert (response.status_code, body) == (206, WHOLE[2:6])
    assert response.headers["content-range"] == "bytes 2-5/12"
    assert response.media_type == "video/webm"
    assert storage.reads == [(rec.media_key, 2, 5)] and storage.lists == []


async def test_a_finalised_recordings_events_are_unpacked_from_their_one_object(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    session = await finalised(services, rec)
    storage.lists.clear()
    storage.reads.clear()  # the stitching read the chunks; playback must not
    storage.piece = 7  # the gzip body comes in small pieces
    response = await events_of(request(services, storage), session)
    body = b"".join([piece async for piece in response.body_iterator])  # type: ignore[attr-defined]
    assert json.loads(body) == EVENT
    assert storage.lists == [] and {key for key, _, _ in storage.reads} == {rec.events_key}


async def test_the_detail_of_a_finalised_session_is_counted_without_listing_the_bucket(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    session = await finalised(services, rec)
    storage.lists.clear()
    detail = await detail_of(request(services, storage), session)
    assert (detail["mediaChunks"], detail["replaySegments"]) == (3, 2)
    assert storage.lists == []
    assert "final" not in detail  # internal: not in the API's shape


async def test_a_finalised_session_without_video_has_no_media_and_without_events_an_empty_replay(
    services: Services, world: World, storage: MemoryStorage
) -> None:
    rec = Recording(world, storage).put(chunks=[], segments=[])
    session = await finalised(services, rec)
    with pytest.raises(Exception, match="no media"):
        await media_of(request(services, storage), session)
    response = await events_of(request(services, storage), session)
    assert b"".join([p async for p in response.body_iterator]) == b"[]"  # type: ignore[attr-defined]
    detail = await detail_of(request(services, storage), session)
    assert (detail["mediaChunks"], detail["replaySegments"]) == (0, 0)


# --- a link instead of a stream --------------------------------------------------------------------------


async def test_a_finalised_recording_is_answered_with_a_short_lived_signed_link_when_asked_and_allowed(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    session = await finalised(services, rec)
    req = request(services, storage, playback_direct=True)
    for answer, key in ((media_of, rec.media_key), (events_of, rec.events_key)):
        storage.reads.clear()
        response = await answer(req, session, True)
        assert response.status_code == 307
        assert response.headers["cache-control"] == "no-store"
        signed = storage.presigned[-1]
        assert (signed.method, signed.key, signed.expires_in_sec) == ("GET", key, LINK_SECONDS)
        assert response.headers["location"] == signed.url
        assert storage.reads == []  # not a byte went through this process


async def test_without_the_setting_or_the_request_it_streams_as_before(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    session = await finalised(services, rec)
    off = await media_of(request(services, storage), session, True)  # PLAYBACK_DIRECT is off
    assert off.status_code == 200
    unasked = await media_of(request(services, storage, playback_direct=True), session)
    assert unasked.status_code == 200
    assert storage.presigned == []


async def test_a_recording_that_is_not_finalised_yet_is_never_linked(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    session = session_of(await rec.row())  # still its chunks
    response = await media_of(request(services, storage, playback_direct=True), session, True)
    assert response.status_code == 200 and storage.presigned == []


async def test_a_link_a_browser_cannot_use_is_not_handed_out(
    services: Services, rec: Recording, storage: MemoryStorage
) -> None:
    session = await finalised(services, rec)

    async def relative(key: str, *, expires_in_sec: int) -> str:
        return f"/api/v1/storage/{key}?sig=x"  # the dev disk's link is relative to the API

    storage.presign_get = relative  # type: ignore[method-assign]
    response = await media_of(request(services, storage, playback_direct=True), session, True)
    assert response.status_code == 200


async def test_over_http_redirect_true_answers_307_only_when_the_server_is_set_to(
    services: Services,
    world: World,
    storage: MemoryStorage,
    clock: ManualClock,
    tmp_path: Path,
    rec: Recording,
) -> None:
    await finalize.run(services, rec.job)
    auth = bearer(world.a.token)
    url = f"/api/v1/orgs/{world.a.org_id}/sessions/{rec.id}"
    for direct in (False, True):
        async with services_for(
            world.mongo, tmp_path, storage=storage, clock=clock, playback_direct=direct
        ) as built:
            async with api_client(make_platform_app(built)) as http:
                for part in ("media", "events"):
                    asked = await http.get(f"{url}/{part}?redirect=true", headers=auth)
                    plain = await http.get(f"{url}/{part}", headers=auth)
                    assert plain.status_code == 200, plain.text  # streaming stays the default
                    assert asked.status_code == (307 if direct else 200), asked.text
                    if direct:
                        assert asked.headers["location"].startswith("https://objects.test/")
                        assert asked.headers["cache-control"] == "no-store"


async def test_finalising_against_a_real_s3_client_under_the_deployments_key_prefix(
    world: World, clock: ManualClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prefixes are the part a dict cannot check: the bucket holds `showbug/<env>/<org>/...`, the code sees `<org>/...`."""
    for name, value in (
        ("AWS_ACCESS_KEY_ID", "t"),
        ("AWS_SECRET_ACCESS_KEY", "t"),
        ("AWS_DEFAULT_REGION", "us-east-1"),
    ):
        monkeypatch.setenv(name, value)
    with mock_aws():
        client = await asyncio.to_thread(boto3.client, "s3", region_name="us-east-1")
        await asyncio.to_thread(client.create_bucket, Bucket=BUCKET)
        s3 = await asyncio.to_thread(
            S3Storage.managed, BUCKET, region="us-east-1", key_prefix="showbug/dev"
        )
        rec = Recording(world, MemoryStorage())
        for i, body in enumerate(CHUNKS):
            await s3.put_object(f"{rec.prefix}/media/{i:06d}.webm", body, "video/webm")
        for i, body in enumerate(SEGMENTS):
            await s3.put_object(f"{rec.prefix}/events/{i:06d}.ndjson", body, "application/x-ndjson")
        async with services_for(
            world.mongo, tmp_path, storage=s3, clock=clock, finalize_drops_sources=True
        ) as built:
            assert await finalize.run(built, rec.job)
        stored = {
            o["Key"]
            for o in (await asyncio.to_thread(client.list_objects_v2, Bucket=BUCKET))["Contents"]
        }
        assert stored == {
            f"showbug/dev/{rec.prefix}/final/media.webm",
            f"showbug/dev/{rec.prefix}/final/events.json.gz",
        }  # the chunks and segments are gone
        head = await asyncio.to_thread(
            client.head_object, Bucket=BUCKET, Key=f"showbug/dev/{rec.prefix}/final/events.json.gz"
        )
        assert (head["ContentEncoding"], head["ContentType"]) == ("gzip", "application/json")
        events = await asyncio.to_thread(
            client.get_object, Bucket=BUCKET, Key=f"showbug/dev/{rec.prefix}/final/events.json.gz"
        )
        assert json.loads(gzip.decompress(events["Body"].read())) == EVENT
        link = await s3.presign_get(f"{rec.prefix}/final/media.webm", expires_in_sec=LINK_SECONDS)
        assert link.startswith("https://") and "showbug/dev/" in link and "Signature" in link
