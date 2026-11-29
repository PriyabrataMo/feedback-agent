"""
Start-up: what stops a deployment from running, and what `open_services` builds, opens and closes.

A start-up check that is too lax lets a pilot's data land in the wrong place (a local disk, the waitlist's
database, a key anyone could derive); one that is too strict keeps a healthy deployment down. So every
rule here has a case that must be refused and a case that must pass, and the order of what is checked,
opened and closed is pinned.
"""

import asyncio
import dataclasses
import secrets
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
import httpx
import pytest
from app_kit import (
    MemoryStorage,
    RecordingWorker,
    ScriptedRealtime,
    api_client,
    make_app,
    make_settings,
    services_for,
)
from fastapi import APIRouter, FastAPI
from mongo_harness import RunningMongo
from pymongo.errors import InvalidOperation

from app import state
from app.config import S3Config, Settings
from app.db import MigrationError, Mongo
from app.realtime.mock import MockProvider
from app.realtime.openai import OpenAIProvider
from app.state import (
    WAITLIST_DATABASE,
    ConfigError,
    NullWorker,
    Services,
    ServicesDep,
    SystemClock,
    build_storage,
    open_services,
    settings_problems,
)
from app.storage import LocalStorage, S3Storage, reset_storage_cache, storage_for
from app.tenancy.passwords import PasswordHasher
from app.tenancy.secretbox import SecretBox, SecretError

SECRET_URI = "mongodb://app:hunter2-do-not-echo@db.example.net/"
FAKE_OPENAI_KEY = "sk-test-do-not-leak"

WAITLIST_PROBLEM = "MONGODB_DB must not be 'showbug': the waitlist's database"
BEHIND_PROBLEM = "database migrations are behind: run `python -m app.cli migrate`"


def production(data_dir: Path, **over: Any) -> Settings:
    """Settings a production deployment can start with: nothing missing, nothing on a local disk."""
    complete: dict[str, Any] = {
        "environment": "production",
        "storage_backend": "s3",
        "s3": S3Config(bucket="showbug-prod", region="eu-west-1"),
        "secrets_key": SecretBox.generate_key(),
        "openai_api_key": "sk-test-not-real",
        "google_client_id": "client-id.apps.googleusercontent.com",
        "mongodb_db": "showbug_app",
    }
    return make_settings(data_dir, **{**complete, **over})


@pytest.fixture
def aws_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fake credentials, so building an S3 client resolves nothing from the machine it runs on."""
    for name in ("AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_ENDPOINT_URL", "AWS_CONFIG_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    reset_storage_cache()
    yield
    reset_storage_cache()


@pytest.fixture
def own_database(
    mongo_server: RunningMongo, created_databases: list[str], raw_client: Any
) -> dict[str, str]:
    """
    Settings that point start-up at a new, empty, throwaway database on the test server, for the tests
    about a connection `open_services` opens itself. (`raw_client` drops what `created_databases` names.)
    """
    name = f"showbug_test_{secrets.token_hex(4)}"
    created_databases.append(name)
    return {"mongodb_uri": mongo_server.uri, "mongodb_db": name}


@pytest.fixture
def connections(monkeypatch: pytest.MonkeyPatch) -> list[Mongo]:
    """Every connection `Mongo.connect` makes during the test, so a test can ask whether one was closed."""
    opened: list[Mongo] = []
    connect = Mongo.connect

    async def recording(uri: str, db_name: str, **options: Any) -> Mongo:
        connection = await connect(uri, db_name, **options)
        opened.append(connection)
        return connection

    monkeypatch.setattr(Mongo, "connect", recording)
    return opened


# --- the start-up checklist -----------------------------------------------------------------------


def test_a_complete_production_configuration_has_no_problems(tmp_path: Path) -> None:
    # Positive control for every refusal below: only the one piece taken away is reported.
    assert settings_problems(production(tmp_path)) == []


@pytest.mark.parametrize("environment", ["development", "test", "Test", " DEVELOPMENT "])
def test_development_and_tests_need_only_a_database(tmp_path: Path, environment: str) -> None:
    settings = make_settings(tmp_path, environment=environment)
    assert not settings.is_production
    assert settings.secrets_key is None and settings.openai_api_key is None
    assert settings_problems(settings) == []


@pytest.mark.parametrize(
    ("over", "problem"),
    [
        pytest.param({"mongodb_uri": None}, "MONGODB_URI is not set", id="no-uri"),
        pytest.param({"mongodb_uri": "  "}, "MONGODB_URI is not set", id="blank-uri"),
        pytest.param({"mongodb_db": ""}, "MONGODB_DB is not set", id="no-database-name"),
        pytest.param({"mongodb_db": " "}, "MONGODB_DB is not set", id="blank-database-name"),
        pytest.param({"mongodb_db": "showbug"}, WAITLIST_PROBLEM, id="waitlist-database"),
        pytest.param({"mongodb_db": "ShowBug"}, WAITLIST_PROBLEM, id="waitlist-database-cased"),
        pytest.param(
            {"storage_backend": "gcs"},
            "STORAGE_BACKEND must be 'local' or 's3'",
            id="unknown-store",
        ),
        pytest.param(
            {"storage_backend": "local"},
            "STORAGE_BACKEND must be 's3' in production",
            id="local-disk",
        ),
        pytest.param(
            {"s3": S3Config(bucket=None, region="eu-west-1")},
            "S3_BUCKET is not set",
            id="no-bucket",
        ),
        pytest.param(
            {"s3": S3Config(bucket=" ", region="eu-west-1")},
            "S3_BUCKET is not set",
            id="blank-bucket",
        ),
        pytest.param(
            {"s3": S3Config(bucket="showbug-prod", region=None)},
            "S3_REGION is not set",
            id="no-region",
        ),
        pytest.param({"secrets_key": None}, "SECRETS_KEY is not set", id="no-secrets-key"),
        pytest.param({"secrets_key": "  "}, "SECRETS_KEY is not set", id="blank-secrets-key"),
        pytest.param({"openai_api_key": None}, "OPENAI_API_KEY is not set", id="no-voice-key"),
        pytest.param({"openai_api_key": ""}, "OPENAI_API_KEY is not set", id="blank-voice-key"),
        pytest.param({"openai_api_key": "  "}, "OPENAI_API_KEY is not set", id="spaces-voice-key"),
        pytest.param(
            {"google_client_id": None}, "GOOGLE_CLIENT_ID is not set", id="no-google-client"
        ),
        pytest.param(
            {"google_client_id": " "}, "GOOGLE_CLIENT_ID is not set", id="blank-google-client"
        ),
    ],
)
def test_production_names_the_one_missing_piece(
    tmp_path: Path, over: dict[str, Any], problem: str
) -> None:
    assert settings_problems(production(tmp_path, **over)) == [problem]


@pytest.mark.parametrize(
    ("over", "problem"),
    [
        pytest.param({"mongodb_uri": None}, "MONGODB_URI is not set", id="no-uri"),
        pytest.param({"mongodb_db": "showbug"}, WAITLIST_PROBLEM, id="waitlist-database"),
        pytest.param({"mongodb_db": "SHOWBUG"}, WAITLIST_PROBLEM, id="waitlist-database-cased"),
        pytest.param(
            {"storage_backend": "gcs"}, "STORAGE_BACKEND must be 'local' or 's3'", id="store"
        ),
        pytest.param({"storage_backend": "s3"}, "S3_BUCKET is not set", id="s3-without-bucket"),
    ],
)
def test_development_still_refuses_what_makes_no_sense_anywhere(
    tmp_path: Path, over: dict[str, Any], problem: str
) -> None:
    assert settings_problems(make_settings(tmp_path, **over)) == [problem]


def test_a_region_is_required_in_production_only(tmp_path: Path) -> None:
    # boto3 finds a region in the environment on a developer's machine; a deployment must say it.
    dev = make_settings(tmp_path, storage_backend="s3", s3=S3Config(bucket="showbug-dev"))
    assert settings_problems(dev) == []
    assert settings_problems(production(tmp_path, s3=S3Config(bucket="showbug-dev"))) == [
        "S3_REGION is not set"
    ]


def test_the_waitlist_database_is_the_one_the_landing_page_writes_to() -> None:
    # The refusal above only protects the waitlist while WAITLIST_DATABASE is the name it really uses.
    source = Path(__file__).resolve().parents[3] / "apps/web/src/lib/mongo.ts"
    if not source.exists():
        pytest.skip("apps/web is not part of this checkout")
    assert f'process.env.MONGODB_DB ?? "{WAITLIST_DATABASE}"' in source.read_text(), (
        "the landing page writes to a different database now: update app.state.WAITLIST_DATABASE"
    )


@pytest.mark.parametrize(
    "environment", ["production", "preprod", "dev", "prod", "staging", "", " ", "Production"]
)
def test_anything_but_development_or_test_counts_as_production(
    tmp_path: Path, environment: str
) -> None:
    # A typo in APP_ENV must fail closed: here a development-style setup is refused four ways.
    settings = make_settings(tmp_path, environment=environment)
    assert settings.is_production
    assert sorted(settings_problems(settings)) == sorted(
        [
            "STORAGE_BACKEND must be 's3' in production",
            "SECRETS_KEY is not set",
            "OPENAI_API_KEY is not set",
            "GOOGLE_CLIENT_ID is not set",
        ]
    )


def test_every_problem_is_reported_in_one_go(tmp_path: Path) -> None:
    # An operator fixing a deployment should not have to restart it once per missing variable.
    settings = production(
        tmp_path,
        mongodb_uri=None,
        mongodb_db="showbug",
        storage_backend="local",
        secrets_key=None,
        openai_api_key=None,
    )
    assert sorted(settings_problems(settings)) == sorted(
        [
            "MONGODB_URI is not set",
            WAITLIST_PROBLEM,
            "STORAGE_BACKEND must be 's3' in production",
            "SECRETS_KEY is not set",
            "OPENAI_API_KEY is not set",
        ]
    )


def test_problems_name_variables_and_never_values(tmp_path: Path) -> None:
    settings = production(
        tmp_path,
        mongodb_uri=SECRET_URI,
        mongodb_db="showbug",
        storage_backend="gcs",
        secrets_key=SecretBox.generate_key(),
        openai_api_key=FAKE_OPENAI_KEY,
    )
    problems = settings_problems(settings)
    assert len(problems) == 2  # positive control: problems were raised while the secrets were set
    report = " | ".join([*problems, str(ConfigError(problems)), repr(settings)])
    for value in (SECRET_URI, "hunter2-do-not-echo", settings.secrets_key, FAKE_OPENAI_KEY):
        assert value and value not in report


def test_a_config_error_keeps_its_own_copy_of_the_problems() -> None:
    problems = ["A is not set", "B is wrong"]
    error = ConfigError(problems)
    problems.append("C is missing")
    assert error.problems == ["A is not set", "B is wrong"]
    assert str(error) == "A is not set; B is wrong"
    assert isinstance(error, RuntimeError)


# --- the object store -----------------------------------------------------------------------------


async def test_the_dev_store_is_a_folder_under_the_data_directory(tmp_path: Path) -> None:
    built = await asyncio.to_thread(build_storage, make_settings(tmp_path))
    assert isinstance(built, LocalStorage)
    assert built.root == await asyncio.to_thread((tmp_path / "objects").resolve)


async def test_the_managed_store_is_our_bucket_with_the_configured_prefix(
    tmp_path: Path, aws_env: None
) -> None:
    s3 = S3Config(bucket="showbug-test", region="eu-west-1", key_prefix="pilots")
    built = await asyncio.to_thread(
        build_storage, make_settings(tmp_path, storage_backend="s3", s3=s3)
    )
    assert isinstance(built, S3Storage)
    assert built.bucket == "showbug-test"
    assert built._full("org/prj/ses/media/000001.webm") == "pilots/org/prj/ses/media/000001.webm"


def test_requests_are_handed_the_managed_store_start_up_built(
    tmp_path: Path, aws_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Building an S3 client reads boto3's models from disk: on a request that would block the event loop."""
    settings = make_settings(tmp_path, storage_backend="s3", s3=S3Config(bucket="showbug-test"))
    built = build_storage(settings)
    monkeypatch.setattr(boto3, "client", lambda *_, **__: pytest.fail("built another S3 client"))
    local = LocalStorage(tmp_path / "objects", "secret")
    assert storage_for(local, "prj_1", settings=settings) is built


@pytest.mark.parametrize(
    "over",
    [
        pytest.param({"storage_backend": "s3"}, id="s3-without-bucket"),
        pytest.param({"storage_backend": "s3", "s3": S3Config(bucket="")}, id="s3-blank-bucket"),
        pytest.param({"storage_backend": "gcs"}, id="unknown-store"),
    ],
)
def test_a_store_that_cannot_be_built_is_a_config_error(
    tmp_path: Path, over: dict[str, Any]
) -> None:
    with pytest.raises(ConfigError, match="STORAGE_BACKEND"):
        build_storage(make_settings(tmp_path, **over))


# --- opening the services: what is checked first -------------------------------------------------


async def test_bad_settings_stop_start_up_before_anything_is_opened(
    tmp_path: Path, connections: list[Mongo]
) -> None:
    with pytest.raises(ConfigError) as caught:
        async with open_services(production(tmp_path, secrets_key=None)):
            pytest.fail("start-up went ahead on bad settings")
    assert caught.value.problems == ["SECRETS_KEY is not set"]
    assert connections == []


@pytest.mark.parametrize("field", ["secrets_key", "secrets_key_previous"])
async def test_a_malformed_secrets_key_stops_start_up_without_echoing_it(
    tmp_path: Path, connections: list[Mongo], field: str
) -> None:
    nearly = SecretBox.generate_key()[:-1]  # the shape of a real key with one character lost
    over = {field: nearly}
    if field == "secrets_key_previous":
        over["secrets_key"] = SecretBox.generate_key()
    with pytest.raises(SecretError) as caught:
        async with open_services(production(tmp_path, **over)):
            pytest.fail("start-up went ahead on a key that cannot seal anything")
    assert caught.value.reason == "bad_key"
    assert nearly not in str(caught.value) and nearly not in repr(caught.value)
    assert connections == []


async def test_production_seals_secrets_under_the_configured_key(db: Mongo, tmp_path: Path) -> None:
    key = SecretBox.generate_key()
    settings = production(tmp_path, secrets_key=key)
    async with open_services(
        settings, mongo=db, storage=MemoryStorage(), realtime=ScriptedRealtime()
    ) as services:
        sealed = services.secrets.seal("a pilot's webhook secret", context="prj_one")
    assert SecretBox([key]).open(sealed, context="prj_one") == "a pilot's webhook secret"
    development_box = SecretBox.from_settings(make_settings(tmp_path))
    with pytest.raises(SecretError):  # and not under the key a development machine derives
        development_box.open(sealed, context="prj_one")


# --- opening the services: the database ------------------------------------------------------------


async def test_start_up_opens_a_connection_of_its_own_and_closes_it_on_the_way_out(
    tmp_path: Path, own_database: dict[str, str], connections: list[Mongo]
) -> None:
    settings = make_settings(tmp_path, **own_database)
    async with open_services(
        settings, storage=MemoryStorage(), realtime=ScriptedRealtime()
    ) as services:
        assert connections == [services.mongo]
        await services.mongo.ping()
        assert await services.mongo.schema_is_current()  # development brought the schema up to date
    with pytest.raises(InvalidOperation):
        await connections[0].ping()


async def test_development_brings_the_schema_up_to_date_and_can_be_repeated(
    fresh_mongo: Any, tmp_path: Path
) -> None:
    mongo = await fresh_mongo()
    assert not await mongo.schema_is_current()
    for _ in range(2):
        async with services_for(mongo, tmp_path):
            assert await mongo.schema_is_current()


async def test_production_refuses_a_database_that_is_behind_and_changes_nothing(
    fresh_mongo: Any, raw_client: Any, tmp_path: Path
) -> None:
    behind = await fresh_mongo()
    raw = raw_client[behind.db_name]
    assert await raw.list_collection_names() == []  # positive control for "changes nothing"

    with pytest.raises(ConfigError) as caught:
        async with open_services(
            production(tmp_path), mongo=behind, storage=MemoryStorage(), realtime=ScriptedRealtime()
        ):
            pytest.fail("production started on a database whose migrations are behind")
    assert caught.value.problems == [BEHIND_PROBLEM]
    assert await raw.list_collection_names() == []  # not even the ledger was created
    await behind.ping()  # the connection was the caller's, so it is still open

    # Once the migrations have run (the operator's `migrate`, here a development start-up), it starts.
    async with services_for(behind, tmp_path):
        pass
    async with open_services(
        production(tmp_path), mongo=behind, storage=MemoryStorage(), realtime=ScriptedRealtime()
    ) as services:
        assert services.settings.is_production


async def test_production_without_an_address_salt_starts_and_says_so_once(
    fresh_mongo: Any, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    mongo = await fresh_mongo()
    async with services_for(mongo, tmp_path):  # migrated, as the deploy does first
        pass
    for salt, warned in ((None, True), ("a-random-salt", False)):
        caplog.clear()
        settings = production(tmp_path, ip_hash_salt=salt, dev_storage_secret="dev-only-secret")
        with caplog.at_level("WARNING", logger="app.state"):
            async with open_services(
                settings, mongo=mongo, storage=MemoryStorage(), realtime=ScriptedRealtime()
            ):
                pass
        said = [r.getMessage() for r in caplog.records if "WAITLIST_IP_SALT" in r.getMessage()]
        assert len(said) == (1 if warned else 0)
        if warned:
            assert "public default" in said[0] and "a-random-salt" not in said[0]


async def test_an_edited_migration_stops_start_up_everywhere(
    fresh_mongo: Any, raw_client: Any, tmp_path: Path
) -> None:
    mongo = await fresh_mongo()
    await mongo.migrate()
    ledger = raw_client[mongo.db_name]["schema_migrations"]
    assert (
        await ledger.update_one({"_id": "0001"}, {"$set": {"checksum": "0" * 64}})
    ).modified_count

    for settings in (production(tmp_path), make_settings(tmp_path)):
        with pytest.raises(MigrationError):
            async with open_services(
                settings, mongo=mongo, storage=MemoryStorage(), realtime=ScriptedRealtime()
            ):
                pytest.fail("started on a database whose applied migration was edited")


async def test_refusing_a_database_that_is_behind_closes_the_connection_it_opened(
    tmp_path: Path, own_database: dict[str, str], connections: list[Mongo], raw_client: Any
) -> None:
    settings = production(tmp_path, **own_database)
    with pytest.raises(ConfigError, match="migrations are behind"):
        async with open_services(settings, storage=MemoryStorage(), realtime=ScriptedRealtime()):
            pytest.fail("production started on a database that has never been migrated")
    assert len(connections) == 1
    with pytest.raises(InvalidOperation):
        await connections[0].ping()
    assert await raw_client[own_database["mongodb_db"]].list_collection_names() == []


# --- opening the services: everything else ---------------------------------------------------------


async def test_without_a_key_the_voice_provider_is_the_mock_one(db: Mongo, tmp_path: Path) -> None:
    async with open_services(
        make_settings(tmp_path), mongo=db, storage=MemoryStorage()
    ) as services:
        assert isinstance(services.realtime, MockProvider)


async def test_with_a_key_the_voice_provider_is_openai_and_its_client_is_closed_afterwards(
    db: Mongo, tmp_path: Path
) -> None:
    settings = make_settings(
        tmp_path, openai_api_key="sk-test-not-real", realtime_model="gpt-test", realtime_voice="v"
    )
    async with open_services(settings, mongo=db, storage=MemoryStorage()) as services:
        provider = services.realtime
        assert isinstance(provider, OpenAIProvider)
        assert (provider._model, provider._voice) == ("gpt-test", "v")
        http = provider._client  # private: nothing else exposes whether it is still open
        assert not http.is_closed
    assert http.is_closed


async def test_a_provider_that_was_passed_in_is_used_as_it_is(db: Mongo, tmp_path: Path) -> None:
    scripted = ScriptedRealtime()
    settings = make_settings(tmp_path, openai_api_key="sk-test-not-real")
    async with open_services(settings, mongo=db, storage=MemoryStorage(), realtime=scripted) as s:
        assert s.realtime is scripted


async def test_development_defaults_are_the_dev_disk_and_the_system_clock(
    db: Mongo, tmp_path: Path
) -> None:
    async with open_services(make_settings(tmp_path), mongo=db) as services:
        assert isinstance(services.storage, LocalStorage)
        assert services.storage.root == await asyncio.to_thread((tmp_path / "objects").resolve)
        assert isinstance(services.clock, SystemClock)
        assert isinstance(services.worker, NullWorker)
        assert isinstance(services.hasher, PasswordHasher)
        assert isinstance(services.secrets, SecretBox)
        assert services.mongo is db


async def test_production_builds_our_bucket_unless_given_a_store(
    db: Mongo, tmp_path: Path, aws_env: None
) -> None:
    async with open_services(production(tmp_path), mongo=db, realtime=ScriptedRealtime()) as s:
        assert isinstance(s.storage, S3Storage)
        assert s.storage.bucket == "showbug-prod"
    given = MemoryStorage()
    async with open_services(
        production(tmp_path), mongo=db, storage=given, realtime=ScriptedRealtime()
    ) as s:
        assert s.storage is given


async def test_the_blocking_parts_of_start_up_run_off_the_event_loop(
    db: Mongo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Building the store reads files (boto3's service models) and making an httpx client loads the CA
    # bundle. Both would stall every request in flight if they ran on the loop.
    loop_thread = threading.get_ident()
    ran_on: dict[str, int] = {}

    build = state.build_storage

    def recording_build(settings: Settings) -> Any:
        ran_on["storage"] = threading.get_ident()
        return build(settings)

    class RecordingClient(httpx.AsyncClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            ran_on["http"] = threading.get_ident()
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(state, "build_storage", recording_build)
    monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)

    settings = make_settings(tmp_path, openai_api_key="sk-test-not-real")
    async with open_services(settings, mongo=db):
        pass
    assert set(ran_on) == {"storage", "http"}
    assert loop_thread not in ran_on.values()


# --- opening the services: the worker -------------------------------------------------------------


async def test_the_worker_factory_gets_the_other_services_and_its_worker_is_stopped_not_started(
    db: Mongo, tmp_path: Path
) -> None:
    received: list[Services] = []
    made = RecordingWorker()

    def factory(services: Services) -> RecordingWorker:
        received.append(services)
        return made

    async with open_services(
        make_settings(tmp_path),
        mongo=db,
        storage=MemoryStorage(),
        realtime=ScriptedRealtime(),
        worker=factory,
    ) as services:
        assert services.worker is made
        (given,) = received
        assert isinstance(given.worker, NullWorker)  # a worker cannot reach itself through services
        for name in ("settings", "mongo", "secrets", "hasher", "storage", "realtime", "clock"):
            assert getattr(given, name) is getattr(services, name), name
        assert (made.started, made.stopped) == (0, 0)  # the web app starts it, not start-up
    assert (made.started, made.stopped) == (0, 1)


async def test_the_worker_is_stopped_when_the_app_fails_too(db: Mongo, tmp_path: Path) -> None:
    made = RecordingWorker()
    with pytest.raises(RuntimeError, match="the app failed"):
        async with open_services(
            make_settings(tmp_path),
            mongo=db,
            storage=MemoryStorage(),
            realtime=ScriptedRealtime(),
            worker=lambda _: made,
        ):
            raise RuntimeError("the app failed")
    assert made.stopped == 1


async def test_a_failure_while_starting_closes_what_was_already_opened(
    tmp_path: Path, own_database: dict[str, str], connections: list[Mongo]
) -> None:
    opened: list[Services] = []

    def failing_factory(services: Services) -> RecordingWorker:
        opened.append(services)
        raise RuntimeError("the worker could not be built")

    settings = make_settings(tmp_path, openai_api_key="sk-test-not-real", **own_database)
    with pytest.raises(RuntimeError, match="the worker could not be built"):
        async with open_services(settings, storage=MemoryStorage(), worker=failing_factory):
            pytest.fail("start-up went ahead without a worker")
    (services,) = opened
    assert isinstance(services.realtime, OpenAIProvider)
    assert services.realtime._client.is_closed
    with pytest.raises(InvalidOperation):
        await connections[0].ping()


async def test_the_worker_stops_while_the_database_and_the_voice_client_are_still_open(
    tmp_path: Path, own_database: dict[str, str]
) -> None:
    # A worker finishing a ticket as the app shuts down still needs both.
    found: dict[str, bool] = {}

    class Checking(RecordingWorker):
        def __init__(self, services: Services) -> None:
            super().__init__()
            self.services = services

        async def stop(self) -> None:
            await super().stop()
            await self.services.mongo.ping()  # raises if the connection was closed first
            provider = self.services.realtime
            assert isinstance(provider, OpenAIProvider)
            found["voice_client_open"] = not provider._client.is_closed

    settings = make_settings(tmp_path, openai_api_key="sk-test-not-real", **own_database)
    async with open_services(settings, storage=MemoryStorage(), worker=Checking):
        pass
    assert found == {"voice_client_open": True}


# --- the services themselves -----------------------------------------------------------------------


def test_services_cannot_be_reassigned(tmp_path: Path) -> None:
    # Tests are not type-checked, so None stands in for the pieces this test does not use.
    services = Services(
        settings=make_settings(tmp_path),
        mongo=None,  # type: ignore[arg-type]
        secrets=None,  # type: ignore[arg-type]
        hasher=None,  # type: ignore[arg-type]
        storage=None,  # type: ignore[arg-type]
        realtime=None,  # type: ignore[arg-type]
        worker=NullWorker(),
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        services.mongo = None  # type: ignore[misc]
    assert isinstance(services.clock, SystemClock)  # the default when none is given


def test_the_system_clock_is_utc_and_follows_real_time() -> None:
    before = datetime.now(UTC)
    now = SystemClock().now()
    after = datetime.now(UTC)
    assert now.utcoffset() == timedelta(0)
    assert before <= now <= after


async def test_the_null_worker_does_nothing_however_often_it_is_asked() -> None:
    worker = NullWorker()
    await worker.start()
    await worker.stop()
    await worker.stop()
    assert worker.wake() is None


async def test_a_route_cannot_run_in_an_app_that_has_no_services(services: Services) -> None:
    router = APIRouter()

    @router.get("/who")
    async def who(held: ServicesDep) -> dict[str, bool]:
        return {"same": held is services}

    async with api_client(make_app(services, router)) as client:  # positive control
        assert (await client.get("/who")).json() == {"same": True}

    bare = FastAPI()
    bare.include_router(router)
    for held in (None, {"settings": "something that is not Services"}):
        bare.state.services = held
        with pytest.raises(RuntimeError, match="no services"):
            async with api_client(bare, raise_app_exceptions=True) as client:
                await client.get("/who")
