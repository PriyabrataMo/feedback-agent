"""
Shared fixtures. The database fixtures talk to a real MongoDB replica set (tests/mongo_harness.py).

Two guards apply to every test:

* The developer's own `.env` may hold a live OpenAI key, a Linear token or a real Atlas URI. They are
  blanked before the first test so nothing can reach a real service through them.
* Async tests run under `blockbuster`, which raises the moment code blocks the event loop: a sync
  file read, a `time.sleep`, a blocking socket. "Non-blocking" is a tested property, not an intention.
"""

import asyncio
import inspect
import os
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from app_kit import (
    MemoryStorage,
    RecordingEmail,
    RecordingWorker,
    ScriptedRealtime,
    return_platform_apps,
    services_for,
)
from mongo_harness import RunningMongo, acquire
from mongo_spy import CommandSpy
from pymongo import AsyncMongoClient
from tenancy_kit import ManualClock, World, seed_two_tenants

from app.db import Mongo
from app.state import Services

_BLANKED = (
    "MONGODB_URI",
    "MONGODB_DB",
    "SECRETS_KEY",
    "SECRETS_KEY_PREVIOUS",
    "OPENAI_API_KEY",
    "LINEAR_API_KEY",
    "LINEAR_TEAM_ID",
    "TICKET_WEBHOOK_URL",
    "TICKET_WEBHOOK_SECRET",
)


def pytest_configure(config: pytest.Config) -> None:
    # Blank rather than delete: python-dotenv never overrides a variable that is already set, so a
    # test that calls Settings.from_env() cannot load these back from apps/api/.env.
    for name in _BLANKED:
        os.environ[name] = ""
    # Under xdist, a mongod this run starts itself is started once, here in the controller, and the
    # workers (which inherit the environment) all use it, each with databases of its own.
    controller = config.getoption("numprocesses", None) and not hasattr(config, "workerinput")
    if controller and not os.environ.get("TEST_MONGODB_URI"):
        try:
            server = acquire()
        except RuntimeError as exc:
            raise pytest.UsageError(str(exc)) from exc
        if server is not None:
            config.stash[_SHARED_MONGO] = server
            os.environ["TEST_MONGODB_URI"] = server.uri


def pytest_unconfigure(config: pytest.Config) -> None:
    server = config.stash.get(_SHARED_MONGO, None)
    if server is not None:
        os.environ.pop("TEST_MONGODB_URI", None)
        server.stop()


_SHARED_MONGO = pytest.StashKey[RunningMongo]()


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    # A test that migrates brand-new databases takes about a second, several under load. Run those
    # first, so that with xdist no worker is still on one of them after the others have finished.
    items.sort(key=lambda item: "fresh_mongo" not in getattr(item, "fixturenames", ()))


# --- no blocking calls on the event loop ----------------------------------------------------------


@pytest.fixture(autouse=True)
def _forbid_blocking_calls(request: pytest.FixtureRequest) -> Iterator[None]:
    """
    Applies to async tests only: the older sync tests drive the app through TestClient, which blocks
    on purpose. PyMongo makes one blocking call, an `os.stat` while it builds the connection
    metadata (pymongo/pool_options.py, get_container_env_info); it runs once per client and is the
    only allow-listed site. A test marked `blocking_data_plane` drives the widget's data plane, whose
    session store is sqlite and blocks by design (app/sessions.py), so it is exempt too.
    """
    exempt = request.node.get_closest_marker("blocking_data_plane") is not None
    if exempt or not inspect.iscoroutinefunction(request.function):
        yield
        return
    from blockbuster import blockbuster_ctx

    with blockbuster_ctx() as bb:
        bb.functions["os.stat"].can_block_in("pymongo/pool_options.py", "get_container_env_info")
        yield


@pytest.fixture(autouse=True)
def _background_waits_pass_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A summary's grace (2 minutes) and a deleted session's late purge (6 minutes) are waits in background
    tasks; here they pass at once, so no test leaves one behind. A test that looks at a wait sets its own.
    """
    from app.integrations import summary
    from app.tenancy import deletion

    async def at_once(_seconds: float) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(summary, "_sleep", at_once)
    monkeypatch.setattr(deletion, "_sleep", at_once)


@pytest.fixture(autouse=True)
def _platform_apps_go_back() -> Iterator[None]:
    yield
    return_platform_apps()


# --- a real MongoDB -------------------------------------------------------------------------------


@pytest.fixture(scope="session")
def mongo_server() -> Iterator[RunningMongo]:
    try:
        server = acquire()
    except RuntimeError as exc:
        pytest.fail(str(exc), pytrace=False)
    if server is None:
        message = (
            "no MongoDB for the data-layer tests: set TEST_MONGODB_URI to a replica set or "
            "MONGOD_BIN to a mongod binary (docs/deploy.md)"
        )
        if os.environ.get("CI"):
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture(scope="session")
def created_databases() -> list[str]:
    return []


@pytest.fixture(scope="session")
def spy() -> CommandSpy:
    return CommandSpy()


@pytest.fixture(scope="session")
def db_name(created_databases: list[str]) -> str:
    name = f"showbug_test_{secrets.token_hex(4)}"
    created_databases.append(name)
    return name


@pytest_asyncio.fixture(scope="session")
async def raw_client(
    mongo_server: RunningMongo, created_databases: list[str]
) -> AsyncIterator[AsyncMongoClient[Any]]:
    """A driver client that bypasses the data layer: the ground truth tests assert against."""
    # A few connections are enough to overlap the per-test resets; more would only add up across xdist workers.
    client: AsyncMongoClient[Any] = AsyncMongoClient(mongo_server.uri, tz_aware=True, maxPoolSize=4)
    try:
        yield client
    finally:
        for name in created_databases:
            await client.drop_database(name)
        await client.close()


@pytest_asyncio.fixture(scope="session")
async def raw(raw_client: AsyncMongoClient[Any], db_name: str) -> Any:
    return raw_client[db_name]


@pytest_asyncio.fixture(scope="session")
async def mongo(mongo_server: RunningMongo, spy: CommandSpy, db_name: str) -> AsyncIterator[Mongo]:
    connection = await Mongo.connect(
        mongo_server.uri, db_name, event_listeners=[spy], app_name="showbug-tests"
    )
    await connection.migrate()
    try:
        yield connection
    finally:
        await connection.close()


@pytest_asyncio.fixture
async def db(mongo: Mongo, raw: Any, spy: CommandSpy) -> Mongo:
    """The shared, migrated database with every collection emptied, for one test."""
    names = [n for n in await raw.list_collection_names() if n != "schema_migrations"]
    await asyncio.gather(*(raw[n].delete_many({}) for n in names))
    spy.reset()
    return mongo


@pytest_asyncio.fixture
async def world(db: Mongo, raw: Any) -> World:
    """`db` with two tenants seeded into it: `a` (alpha) and `b` (bravo), each with two projects."""
    a, b = await seed_two_tenants(raw)
    return World(db, raw, a, b)


# --- the application around that database ---------------------------------------------------------------


@pytest.fixture
def clock() -> ManualClock:
    """Time that moves only when a test moves it, starting at tenancy_kit.NOW (see the note there)."""
    return ManualClock()


@pytest.fixture
def storage() -> MemoryStorage:
    return MemoryStorage()


@pytest.fixture
def realtime() -> ScriptedRealtime:
    return ScriptedRealtime()


@pytest.fixture
def worker() -> RecordingWorker:
    return RecordingWorker()


@pytest.fixture
def email() -> RecordingEmail:
    return RecordingEmail()


@pytest_asyncio.fixture
async def services(
    world: World,
    spy: CommandSpy,
    clock: ManualClock,
    storage: MemoryStorage,
    realtime: ScriptedRealtime,
    worker: RecordingWorker,
    email: RecordingEmail,
    tmp_path: Path,
) -> AsyncIterator[Services]:
    """
    `Services` around `world`, built by `open_services` with the fakes from the fixtures above: the same
    objects, so a test can drive `clock`, read `storage`, script `realtime` and read the `email` that was
    sent while the app uses them.
    """
    async with services_for(
        world.mongo,
        tmp_path,
        storage=storage,
        realtime=realtime,
        worker=worker,
        clock=clock,
        email=email,
    ) as built:
        spy.reset()  # building the services ran the (no-op) migration; tests count commands from here
        yield built


@pytest_asyncio.fixture
async def fresh_mongo(
    mongo_server: RunningMongo,
    spy: CommandSpy,
    created_databases: list[str],
    raw_client: AsyncMongoClient[Any],
) -> AsyncIterator[Callable[[], Awaitable[Mongo]]]:
    """A factory for connections to brand-new, unmigrated databases (migration tests)."""
    opened: list[Mongo] = []
    names: list[str] = []

    async def make() -> Mongo:
        name = f"showbug_test_{secrets.token_hex(4)}"
        created_databases.append(name)
        names.append(name)
        connection = await Mongo.connect(
            mongo_server.uri, name, event_listeners=[spy], app_name="showbug-tests"
        )
        opened.append(connection)
        return connection

    try:
        yield make
    finally:
        for connection in opened:
            await connection.close()
        # Dropped now rather than at the end of the run: every collection and index of a database
        # holds server memory, and xdist workers make many of them at once.
        for name in names:
            await raw_client.drop_database(name)
            created_databases.remove(name)
