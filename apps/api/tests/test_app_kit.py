"""
The fakes and fixtures other tests drive the API with. A fake that is easier on the code than the real
thing would turn into a test that passes against production's failure, so each fake is held to the rule
it stands in for: S3's signed Content-Type, a provider that fails with a message worth hiding, a clock
that never moves by itself.
"""

from pathlib import Path

import httpx
import pytest
from app_kit import (
    PROVIDER_LEAK,
    MemoryStorage,
    RecordingWorker,
    ScriptedRealtime,
    SignatureMismatch,
    api_client,
    assert_error,
    assert_flat_error,
    bearer,
    make_app,
    make_settings,
    sdk_headers,
    services_for,
)
from fastapi import APIRouter
from mongo_spy import CommandSpy
from tenancy_kit import NOW, ManualClock, World, database_snapshot

from app.state import NullWorker, Services, ServicesDep
from app.tenancy import NotFound

KEY = "org_alpha/prj_alpha_1/ses_alpha_0/media/000001.webm"


# --- MemoryStorage --------------------------------------------------------------------------------


async def test_a_put_url_takes_only_the_content_type_it_was_signed_for(
    storage: MemoryStorage,
) -> None:
    url = await storage.presign_put(
        KEY, content_type="video/webm", content_length=1, expires_in_sec=300
    )
    with pytest.raises(SignatureMismatch, match="video/webm"):
        await storage.browser_put(url, b"x", content_type="video/webm;codecs=vp9")
    with pytest.raises(SignatureMismatch):
        await storage.browser_put(url, b"x", content_type="video/mp4")
    assert storage.objects == {}  # a refused PUT stores nothing

    await storage.browser_put(url, b"x", content_type="video/webm")  # the signed type works
    assert storage.objects == {KEY: (b"x", "video/webm")}


async def test_a_put_url_takes_only_the_length_it_was_signed_for(storage: MemoryStorage) -> None:
    url = await storage.presign_put(
        KEY, content_type="video/webm", content_length=4, expires_in_sec=300
    )
    for body in (b"", b"abc", b"abcde"):
        with pytest.raises(SignatureMismatch, match="4 bytes"):
            await storage.browser_put(url, body, content_type="video/webm")
    assert storage.objects == {}  # a refused PUT stores nothing

    await storage.browser_put(url, b"abcd", content_type="video/webm")
    assert storage.objects[KEY][0] == b"abcd"


async def test_sizes_and_ranges_are_read_without_reading_the_whole_object(
    storage: MemoryStorage,
) -> None:
    await storage.put_object("a/1", b"0123456789", "video/webm")
    await storage.put_object("a/0", b"ab", "video/webm")
    await storage.put_object("ab/0", b"x", "video/webm")
    assert await storage.list_sizes("a/") == [("a/0", 2), ("a/1", 10)]

    storage.piece = 4
    assert [piece async for piece in storage.read_range("a/1", 2, 9)] == [b"2345", b"6789"]
    assert [piece async for piece in storage.read_range("a/1", 0, 0)] == [b"0"]
    assert storage.reads == [("a/1", 2, 9), ("a/1", 0, 0)] and storage.gets == []


async def test_a_url_the_store_did_not_sign_is_refused(storage: MemoryStorage) -> None:
    url = await storage.presign_put(
        KEY, content_type="video/webm", content_length=1, expires_in_sec=300
    )
    for forged in (
        url + "&extra=1",
        url.replace("method=PUT", "method=GET"),
        "https://objects.test/x",
    ):
        with pytest.raises(SignatureMismatch):
            await storage.browser_put(forged, b"x", content_type="video/webm")
    assert storage.objects == {}
    await storage.browser_put(url, b"x", content_type="video/webm")
    assert KEY in storage.objects


async def test_every_signature_is_a_fresh_url_bound_to_its_method(storage: MemoryStorage) -> None:
    first = await storage.presign_put(
        KEY, content_type="video/webm", content_length=4, expires_in_sec=300
    )
    second = await storage.presign_put(
        KEY, content_type="video/webm", content_length=1, expires_in_sec=300
    )
    read = await storage.presign_get(KEY, expires_in_sec=60)
    assert len({first, second, read}) == 3

    with pytest.raises(SignatureMismatch):
        await storage.browser_put(read, b"x", content_type="video/webm")  # a read url cannot write
    await storage.browser_put(first, b"body", content_type="video/webm")
    assert await storage.browser_get(read) == b"body"
    with pytest.raises(SignatureMismatch):
        await storage.browser_get(first)  # and a write url cannot read


async def test_presign_records_what_it_was_asked_to_sign(storage: MemoryStorage) -> None:
    await storage.presign_put("k1", content_type="video/mp4", content_length=9, expires_in_sec=300)
    await storage.presign_get("k1", expires_in_sec=60)
    assert [(p.method, p.key, p.content_type, p.expires_in_sec) for p in storage.presigned] == [
        ("PUT", "k1", "video/mp4", 300),
        ("GET", "k1", None, 60),
    ]


async def test_listing_is_sorted_and_stays_under_the_prefix(storage: MemoryStorage) -> None:
    for key in ("a/2", "a/1", "ab/1", "b/1"):
        await storage.put_object(key, b"x", "text/plain")
    assert await storage.list("a/") == ["a/1", "a/2"]  # "ab/1" is a different prefix
    assert await storage.list("") == ["a/1", "a/2", "ab/1", "b/1"]
    assert await storage.list("zzz/") == []


async def test_delete_is_idempotent_and_get_of_a_missing_key_is_none(
    storage: MemoryStorage,
) -> None:
    await storage.put_object("a/1", b"one", "text/plain")
    await storage.put_object("a/2", b"two", "text/plain")
    await storage.delete("a/1")
    await storage.delete("a/1")  # already gone
    assert await storage.get_object("a/1") is None
    assert await storage.get_object("a/2") == b"two"


# --- ScriptedRealtime -----------------------------------------------------------------------------


async def test_the_scripted_provider_answers_like_the_mock_and_keeps_what_it_was_asked(
    realtime: ScriptedRealtime,
) -> None:
    session = await realtime.create_client_session(instructions="be brief")
    other = await realtime.create_client_session(instructions="be kind")
    assert session.instructions == "be brief"
    assert session.provider == "mock"
    assert session.client_secret != other.client_secret  # one per call, like the real thing
    assert realtime.calls == ["be brief", "be kind"]
    assert set(session.to_api()) == {
        "provider",
        "model",
        "clientSecret",
        "expiresAt",
        "connectUrl",
        "instructions",
    }


async def test_fail_next_fails_exactly_the_calls_it_was_told_to(realtime: ScriptedRealtime) -> None:
    realtime.fail_next(times=2)
    for _ in range(2):
        with pytest.raises(RuntimeError, match=PROVIDER_LEAK):
            await realtime.create_client_session(instructions="x")
    assert (await realtime.create_client_session(instructions="x")).provider == "mock"
    assert len(realtime.calls) == 3  # the failed calls were made too


async def test_fail_next_raises_the_error_it_was_given(realtime: ScriptedRealtime) -> None:
    realtime.fail_next(TimeoutError("slow upstream"))
    with pytest.raises(TimeoutError, match="slow upstream"):
        await realtime.create_client_session(instructions="x")
    await realtime.create_client_session(
        instructions="x"
    )  # one failure was asked for, one was given


# --- RecordingWorker and ManualClock --------------------------------------------------------------


async def test_the_recording_worker_counts_each_call_separately(worker: RecordingWorker) -> None:
    worker.wake()
    worker.wake()
    await worker.start()
    await worker.stop()
    await worker.stop()
    assert (worker.started, worker.stopped, worker.wakes) == (1, 2, 2)


def test_the_clock_fixture_starts_each_test_at_the_same_time(clock: ManualClock) -> None:
    assert clock.now() == NOW
    clock.advance(days=3)  # a test that moves it leaves nothing behind for the next one
    assert clock.now() > NOW


def test_a_second_test_still_sees_an_unmoved_clock(clock: ManualClock) -> None:
    assert clock.now() == NOW


# --- settings and services ------------------------------------------------------------------------


def test_make_settings_reads_nothing_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-not-for-tests")
    monkeypatch.setenv("MONGODB_URI", "mongodb://real-cluster.invalid/")
    monkeypatch.setenv("APP_ENV", "production")
    settings = make_settings(tmp_path)
    assert settings.openai_api_key is None
    assert settings.mongodb_uri == "mongodb://placeholder.invalid/"
    assert settings.environment == "test" and not settings.is_production
    assert settings.data_dir == tmp_path
    assert make_settings(tmp_path, realtime_voice="alloy").realtime_voice == "alloy"


async def test_the_services_fixture_hands_the_app_the_same_objects_the_test_holds(
    services: Services,
    world: World,
    clock: ManualClock,
    storage: MemoryStorage,
    realtime: ScriptedRealtime,
    worker: RecordingWorker,
) -> None:
    assert services.mongo is world.mongo
    assert services.clock is clock
    assert services.storage is storage
    assert services.realtime is realtime
    assert services.worker is worker
    assert services.settings.environment == "test"
    assert (worker.started, worker.stopped) == (0, 0)  # open_services never starts a worker


async def test_building_services_only_checks_the_migrations_and_the_fixture_resets_the_spy(
    world: World, spy: CommandSpy, tmp_path: Path
) -> None:
    before = await database_snapshot(world.raw)
    spy.reset()
    async with services_for(world.mongo, tmp_path):
        built = list(spy.events)
    # Positive control for the fixture's `spy.reset()`: building did send commands, all reads of the
    # migration ledger, so a test counting commands would see them if the fixture did not clear them.
    assert built
    assert {(e.command, e.collection) for e in built} == {("find", "schema_migrations")}
    assert await database_snapshot(world.raw) == before


async def test_services_for_stops_the_worker_without_starting_it_and_leaves_the_connection_open(
    world: World, worker: RecordingWorker, tmp_path: Path
) -> None:
    async with services_for(world.mongo, tmp_path, worker=worker):
        pass
    assert (worker.started, worker.stopped) == (0, 1)
    await world.mongo.ping()  # the connection belongs to the test: services did not close it


async def test_services_for_uses_a_null_worker_unless_given_one(
    world: World, tmp_path: Path
) -> None:
    async with services_for(world.mongo, tmp_path) as services:
        assert isinstance(services.worker, NullWorker)


async def test_services_for_passes_extra_keywords_to_the_settings(
    world: World, tmp_path: Path
) -> None:
    async with services_for(world.mongo, tmp_path, realtime_voice="alloy") as services:
        assert services.settings.realtime_voice == "alloy"
    async with services_for(world.mongo, tmp_path) as services:
        assert services.settings.realtime_voice == make_settings(tmp_path).realtime_voice


# --- an app to send requests to -------------------------------------------------------------------


async def test_make_app_installs_the_services_and_the_error_handlers(services: Services) -> None:
    router = APIRouter()

    @router.get("/who")
    async def who(held: ServicesDep) -> dict[str, bool]:
        return {"same": held is services}

    @router.get("/missing")
    async def missing() -> None:
        raise NotFound()

    app = make_app(services, router)
    async with api_client(app) as client:
        assert (await client.get("/who")).json() == {"same": True}
        assert_error(await client.get("/missing"), 404, "not_found")


async def test_api_client_answers_an_unhandled_error_with_500_unless_asked_to_raise(
    services: Services,
) -> None:
    router = APIRouter()

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("kaboom")

    app = make_app(services, router)
    async with api_client(app) as client:
        assert_error(await client.get("/boom"), 500, "internal")
    with pytest.raises(RuntimeError, match="kaboom"):
        async with api_client(app, raise_app_exceptions=True) as client:
            await client.get("/boom")


# --- request and response helpers -----------------------------------------------------------------


def test_the_header_helpers_send_only_what_they_are_given() -> None:
    assert bearer("dbt_abc") == {"Authorization": "Bearer dbt_abc"}
    assert sdk_headers("pk_abc") == {"X-Public-Key": "pk_abc"}
    assert sdk_headers("pk_abc", session_token="sst_def", origin="https://app.example") == {
        "X-Public-Key": "pk_abc",
        "X-Session-Token": "sst_def",
        "Origin": "https://app.example",
    }


def test_assert_error_accepts_the_documented_shape_and_nothing_else() -> None:
    no_store = {"Cache-Control": "no-store"}
    good = {"error": {"code": "not_found", "message": "Not found."}}
    assert_error(httpx.Response(404, json=good, headers=no_store), 404, "not_found")
    wrong = [
        httpx.Response(404, json=good),  # cacheable
        httpx.Response(404, json={"error": {**good["error"], "detail": "x"}}, headers=no_store),
        httpx.Response(404, json={**good, "detail": "x"}, headers=no_store),
        httpx.Response(404, json={"error": "not_found"}, headers=no_store),  # the data plane's form
        httpx.Response(403, json=good, headers=no_store),  # wrong status
        httpx.Response(404, json={"error": {"code": "gone", "message": "m"}}, headers=no_store),
        httpx.Response(404, json={"error": {"code": "not_found", "message": ""}}, headers=no_store),
        httpx.Response(404, json=good, headers={"Cache-Control": "max-age=60"}),
    ]
    for response in wrong:
        with pytest.raises(AssertionError):
            assert_error(response, 404, "not_found")


def test_assert_flat_error_is_the_data_planes_form() -> None:
    no_store = {"Cache-Control": "no-store"}
    assert_flat_error(
        httpx.Response(404, json={"error": "not_found"}, headers=no_store), 404, "not_found"
    )
    wrong = [
        httpx.Response(
            404, json={"error": {"code": "not_found", "message": "m"}}, headers=no_store
        ),
        httpx.Response(404, json={"error": "not_found"}),  # cacheable
    ]
    for response in wrong:
        with pytest.raises(AssertionError):
            assert_flat_error(response, 404, "not_found")
