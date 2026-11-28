"""
The landing page's waitlist form, answered by the API: POST /api/v1/waitlist.

Two promises matter more than the rest, so most of the file defends them:

* The documents already in the production waitlist are never touched. The route only adds: a repeat address
  answers success and changes nothing, and the wire shows no command that could change, remove or rename
  anything (`test_the_waitlist_is_only_ever_appended_to`).
* The address and the company never reach a log or an answer, not even when a driver error quotes them.

Every database here is a throwaway one on the test replica set (tests/mongo_harness.py refuses a hosted
cluster). The waitlist gets a database of its own per test, as in production, apart from the tenant one.
"""

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import assert_error, make_app, services_for
from mongo_harness import RunningMongo
from pymongo import AsyncMongoClient, monitoring
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import OperationFailure
from tenancy_kit import NOW, ManualClock

from app.config import Settings
from app.db import Mongo, TenancyViolation, Unavailable
from app.main import create_app
from app.ratelimit import RateLimiter
from app.routes import waitlist
from app.routes.waitlist import PATH, hash_ip
from app.state import Services
from app.tenancy.sdk_keys import SdkKeys

SALT = "test-salt-not-a-secret"
LANDING = "https://showbugai.com"
ORIGINS = (LANDING, "https://www.showbugai.com", "http://localhost:3000")
IP = "203.0.113.7"

SENT_EMAIL = "  Visitor.Test+Tag@Example.COM "
EMAIL = "visitor.test+tag@example.com"
COMPANY = "Acme Rockets"
WORKFLOW = "Support rewrites Intercom messages in Linear."
CHROME_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36"
)
BROWSER = {"user-agent": CHROME_UA, "accept-language": "en-IN,en;q=0.9", "origin": LANDING}

TELEMETRY: dict[str, Any] = {
    "referrer": "https://news.example/post",
    "landingPath": "/",
    "utm": {"source": "hn", "campaign": "launch"},
    "timezone": "Asia/Kolkata",
    "language": "en-IN",
    "screen": {"w": 1512, "h": 982},
    "viewport": {"w": 1200, "h": 800},
    "dpr": 2,
    "timeToSubmitMs": 8123,
}
NO_TELEMETRY: dict[str, Any] = {
    "referrer": None,
    "landingPath": None,
    "utm": {},
    "timezone": None,
    "language": None,
    "screen": None,
    "viewport": None,
    "dpr": None,
    "timeToSubmitMs": None,
}


def signup(**over: Any) -> dict[str, Any]:
    """What the landing page's form posts."""
    body: dict[str, Any] = {
        "email": SENT_EMAIL,
        "company": COMPANY,
        "role": "support",
        "workflow": WORKFLOW,
        "source": "landing-pilot",
        "website": "",
        "client": TELEMETRY,
    }
    return body | over


@dataclass
class Env:
    services: Services
    app: Any
    db_name: str
    coll: Any  # the driver's collection: the ground truth the tests read


@pytest_asyncio.fixture
async def env(
    mongo: Mongo,
    raw_client: AsyncMongoClient[Any],
    created_databases: list[str],
    tmp_path: Path,
    clock: ManualClock,
) -> AsyncIterator[Env]:
    name = f"showbug_test_{secrets.token_hex(4)}_waitlist"
    created_databases.append(name)
    async with services_for(
        mongo,
        tmp_path,
        clock=clock,
        waitlist_db=name,
        waitlist_ip_salt=SALT,
        waitlist_allowed_origins=ORIGINS,
    ) as services:
        yield Env(services, make_app(services, waitlist.router), name, raw_client[name]["waitlist"])


@asynccontextmanager
async def visitor(app: Any, ip: str = IP) -> AsyncIterator[httpx.AsyncClient]:
    """A browser at `ip`: the rate limit is per address, so the address is part of the test."""
    transport = httpx.ASGITransport(app=app, client=(ip, 4321))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


async def stored(env: Env) -> list[dict[str, Any]]:
    return [doc async for doc in env.coll.find({}, {"_id": 0}).sort("email")]


# --- a sign-up, in the shape the landing page always wrote ------------------------------------------------


async def test_a_signup_is_stored_in_the_shape_the_landing_page_used(env: Env) -> None:
    async with visitor(env.app) as http:
        response = await http.post(PATH, json=signup(), headers=BROWSER)
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert response.headers["cache-control"] == "no-store"
    ip_hash = hash_ip(IP, SALT)
    assert len(ip_hash) == 32
    assert await stored(env) == [
        {
            "email": EMAIL,
            "emailDomain": "example.com",
            "company": COMPANY,
            "role": "support",
            "workflow": WORKFLOW,
            "client": TELEMETRY,
            "request": {
                "userAgent": CHROME_UA,
                "browser": "Chrome",
                "os": "macOS",
                "device": "desktop",
                "acceptLanguage": "en-IN,en;q=0.9",
                "country": None,
                "region": None,
                "city": None,
                "ipHash": ip_hash,
            },
            "source": "landing-pilot",
            "ipHash": ip_hash,
            "createdAt": NOW,
            "lastSeenAt": NOW,
            "submitCount": 1,
        }
    ]


async def test_the_stored_values_have_the_types_the_landing_page_gave_them(env: Env) -> None:
    async with visitor(env.app) as http:
        await http.post(PATH, json=signup(), headers=BROWSER)
    cursor = await env.coll.aggregate(
        [
            {
                "$project": {
                    "_id": 0,
                    "count": {"$type": "$submitCount"},
                    "dpr": {"$type": "$client.dpr"},
                    "width": {"$type": "$client.screen.w"},
                    "created": {"$type": "$createdAt"},
                    "seen": {"$type": "$lastSeenAt"},
                }
            }
        ]
    )
    rows = await cursor.to_list()
    assert rows == [
        {"count": "int", "dpr": "int", "width": "int", "created": "date", "seen": "date"}
    ]


async def test_an_email_only_signup_has_no_pilot_fields_and_no_telemetry(env: Env) -> None:
    async with visitor(env.app) as http:
        response = await http.post(
            PATH, json={"email": "solo@example.com"}, headers={"user-agent": ""}
        )
    assert response.status_code == 200
    [doc] = await stored(env)
    assert {"company", "role", "workflow"}.isdisjoint(doc)
    assert doc["client"] == NO_TELEMETRY
    assert doc["source"] == "landing-waitlist"
    assert doc["request"]["device"] == "unknown" and doc["request"]["browser"] == "Other"
    assert doc["request"]["acceptLanguage"] is None


@pytest.mark.parametrize(
    ("agent", "browser", "os", "device"),
    [
        (
            "Mozilla/5.0 (Windows NT 10.0) Gecko/20100101 Firefox/131.0",
            "Firefox",
            "Windows",
            "desktop",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0) Chrome/130.0 Safari/537.36 Edg/130.0",
            "Edge",
            "Windows",
            "desktop",
        ),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1 Mobile",
            "Safari",
            "iOS",
            "mobile",
        ),
        ("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) Safari/604.1", "Safari", "iOS", "tablet"),
        (
            "Mozilla/5.0 (Linux; Android 14) Chrome/130.0 Mobile Safari/537.36",
            "Chrome",
            "Android",
            "mobile",
        ),
        (
            "Mozilla/5.0 (X11; Linux x86_64) HeadlessChrome/130.0 Safari/537.36",
            "Chrome",
            "Linux",
            "bot",
        ),
        ("curl/8.5.0", "Other", "Other", "desktop"),
    ],
)
async def test_the_browser_and_device_are_read_from_the_user_agent(
    env: Env, agent: str, browser: str, os: str, device: str
) -> None:
    async with visitor(env.app) as http:
        await http.post(PATH, json={"email": "ua@example.com"}, headers={"user-agent": agent})
    [doc] = await stored(env)
    assert (doc["request"]["browser"], doc["request"]["os"], doc["request"]["device"]) == (
        browser,
        os,
        device,
    )


async def test_control_characters_in_headers_are_dropped_and_long_ones_cut(env: Env) -> None:
    async with visitor(env.app) as http:
        await http.post(
            PATH,
            json={"email": "ua@example.com"},
            headers={"user-agent": "A" * 500, "accept-language": "en\x07-US" + "x" * 200},
        )
    [doc] = await stored(env)
    assert doc["request"]["userAgent"] == "A" * 400
    assert doc["request"]["acceptLanguage"] == ("en-US" + "x" * 200)[:100]


async def test_the_raw_address_is_never_stored(env: Env) -> None:
    async with visitor(env.app) as http:
        await http.post(
            PATH, json=signup(), headers={**BROWSER, "x-forwarded-for": "198.51.100.99"}
        )
    [doc] = await stored(env)
    assert IP not in repr(doc) and "198.51.100.99" not in repr(doc)


# --- what is already there is never touched ----------------------------------------------------------------


async def test_a_repeat_address_adds_nothing_and_changes_nothing(
    env: Env, clock: ManualClock
) -> None:
    async with visitor(env.app) as http:
        await http.post(PATH, json=signup(), headers=BROWSER)
        before = await stored(env)
        clock.advance(hours=1)
        again = await http.post(
            PATH,
            json=signup(
                email="VISITOR.TEST+TAG@example.com",
                company="Another Co",
                role="founder",
                workflow="something else",
                source="landing-waitlist",
                client=NO_TELEMETRY,
            ),
            headers={"user-agent": "Firefox/131.0", "origin": LANDING},
        )
    assert again.status_code == 200
    assert again.json() == {"ok": True}
    assert await stored(env) == before
    assert before[0]["submitCount"] == 1 and before[0]["lastSeenAt"] == NOW


async def test_a_document_the_landing_page_wrote_is_left_exactly_as_it_was(env: Env) -> None:
    legacy = {
        "email": "legacy@example.com",
        "emailDomain": "example.com",
        "company": "Old Co",
        "client": NO_TELEMETRY,
        "request": {"userAgent": "", "ipHash": "a" * 32, "region": "Karnataka"},
        "source": "landing-waitlist",
        "ipHash": "a" * 32,
        "createdAt": datetime(2025, 1, 1, tzinfo=UTC),
        "lastSeenAt": datetime(2025, 3, 3, tzinfo=UTC),
        "submitCount": 4,
        "addedByHand": "keep me",
    }
    await env.coll.insert_one(dict(legacy))
    async with visitor(env.app) as http:
        response = await http.post(PATH, json=signup(email="Legacy@Example.com"), headers=BROWSER)
        await http.post(PATH, json=signup(email="new@example.com"), headers=BROWSER)
    assert response.status_code == 200
    docs = await stored(env)
    assert [doc["email"] for doc in docs] == ["legacy@example.com", "new@example.com"]
    assert docs[0] == legacy


async def test_the_waitlist_is_only_ever_appended_to(
    mongo_server: RunningMongo, created_databases: list[str], tmp_path: Path
) -> None:
    """Read off the wire: no command the waitlist sends could change, remove or rename what is stored."""

    class Wire(monitoring.CommandListener):
        def __init__(self) -> None:
            self.commands: list[tuple[str, dict[str, Any]]] = []

        def started(self, event: monitoring.CommandStartedEvent) -> None:
            if event.database_name == waitlist_db:
                self.commands.append((event.command_name, dict(event.command)))

        def succeeded(self, event: monitoring.CommandSucceededEvent) -> None:
            pass

        def failed(self, event: monitoring.CommandFailedEvent) -> None:
            pass

    waitlist_db = f"showbug_test_{secrets.token_hex(4)}_waitlist"
    tenant_db = f"showbug_test_{secrets.token_hex(4)}"
    created_databases.extend([waitlist_db, tenant_db])
    wire = Wire()
    async with await Mongo.connect(
        mongo_server.uri, tenant_db, event_listeners=[wire], app_name="showbug-tests"
    ) as connection:
        wl = connection.waitlist(waitlist_db)
        document = {"email": "a@example.com", "submitCount": 1}
        assert await wl.add(document) is True
        assert await wl.add(document) is False
        await wl.ensure_indexes()
        await wl.ensure_indexes()
    names = {name for name, _ in wire.commands}
    assert names <= {"update", "listIndexes", "aggregate", "createIndexes", "getMore"}, names
    for name, command in wire.commands:
        if name == "update":
            assert all(
                set(statement["u"]) == {"$setOnInsert"} and statement["upsert"] is True
                for statement in command["updates"]
            )
        if name == "aggregate":
            assert all({"$out", "$merge"}.isdisjoint(stage) for stage in command["pipeline"])


# --- what a visitor may send -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "email",
    [
        "not-an-email",
        "a@b",
        "",
        "   ",
        "a@@b.com",
        "a b@example.com",
        ".a@example.com",
        "a..b@example.com",
        "a@example.c",
        "ünï@example.com",
        "x" * 250 + "@b.com",
        None,
        123,
        ["a@example.com"],
    ],
)
async def test_an_invalid_email_is_refused_and_not_echoed(env: Env, email: Any) -> None:
    async with visitor(env.app) as http:
        response = await http.post(PATH, json={"email": email}, headers=BROWSER)
    assert_error(response, 422, "invalid")
    assert str(email) not in response.text or not str(email).strip()
    assert await stored(env) == []


@pytest.mark.parametrize(
    "over",
    [
        pytest.param({"role": "ceo"}, id="role"),
        pytest.param({"company": "x" * 121}, id="company-long"),
        pytest.param({"company": "Acme\nRockets"}, id="company-newline"),
        pytest.param({"workflow": "x" * 601}, id="workflow-long"),
        pytest.param({"workflow": "bell\x07"}, id="workflow-control"),
        pytest.param({"source": "x" * 65}, id="source-long"),
        pytest.param({"source": "a\nb"}, id="source-newline"),
        pytest.param({"website": "x" * 257}, id="honeypot-long"),
        pytest.param({"company": 5}, id="company-not-text"),
        pytest.param({"client": {"referrer": None}}, id="telemetry-incomplete"),
        pytest.param({"client": {**TELEMETRY, "dpr": 11}}, id="dpr-over"),
        pytest.param({"client": {**TELEMETRY, "dpr": 0}}, id="dpr-zero"),
        pytest.param({"client": {**TELEMETRY, "screen": {"w": 0, "h": 5}}}, id="screen-zero"),
        pytest.param({"client": {**TELEMETRY, "screen": {"w": 20001, "h": 5}}}, id="screen-over"),
        pytest.param({"client": {**TELEMETRY, "timeToSubmitMs": -1}}, id="time-negative"),
        pytest.param({"client": {**TELEMETRY, "timeToSubmitMs": 86_400_001}}, id="time-over"),
        pytest.param({"client": {**TELEMETRY, "referrer": "x" * 301}}, id="referrer-long"),
        pytest.param({"client": {**TELEMETRY, "utm": {"source": "x" * 101}}}, id="utm-long"),
        pytest.param({"client": {**TELEMETRY, "utm": {"source": None}}}, id="utm-null"),
        pytest.param({"client": None}, id="telemetry-null"),
    ],
)
async def test_every_field_is_bounded_as_it_was_on_the_landing_page(
    env: Env, over: dict[str, Any]
) -> None:
    async with visitor(env.app) as http:
        response = await http.post(PATH, json=signup(**over), headers=BROWSER)
    assert_error(response, 422, "invalid")
    assert EMAIL not in response.text and COMPANY not in response.text
    assert await stored(env) == []


async def test_unknown_keys_are_dropped_not_refused(env: Env) -> None:
    body = signup(client={**TELEMETRY, "utm": {"source": "hn", "other": "dropped"}, "extra": 1})
    body["isAdmin"] = True
    async with visitor(env.app) as http:
        response = await http.post(PATH, json=body, headers=BROWSER)
    assert response.status_code == 200
    [doc] = await stored(env)
    assert "isAdmin" not in doc and "extra" not in doc["client"]
    assert doc["client"]["utm"] == {"source": "hn"}


async def test_the_edges_of_every_bound_are_accepted(env: Env) -> None:
    edge = {
        "email": "a" * 242 + "@example.com",  # 254 characters
        "company": "c" * 120,
        "workflow": "line one\nline two\ttabbed\r\n" + "w" * 540,
        "source": "s" * 64,
        "client": {
            **TELEMETRY,
            "referrer": "r" * 300,
            "landingPath": "/" * 200,
            "timezone": "t" * 64,
            "language": "l" * 35,
            "dpr": 10,
            "screen": {"w": 20_000, "h": 1},
            "timeToSubmitMs": 86_400_000,
            "utm": {key: "u" * 100 for key in ("source", "medium", "campaign", "term", "content")},
        },
    }
    async with visitor(env.app) as http:
        response = await http.post(PATH, json=edge, headers=BROWSER)
    assert response.status_code == 200, response.text
    assert len(await stored(env)) == 1


async def test_a_float_pixel_ratio_is_kept_as_it_came(env: Env) -> None:
    async with visitor(env.app) as http:
        await http.post(PATH, json=signup(client={**TELEMETRY, "dpr": 1.5}), headers=BROWSER)
    [doc] = await stored(env)
    assert doc["client"]["dpr"] == 1.5


@pytest.mark.parametrize(
    "raw",
    [b"", b"not json", b"[]", b'"text"', b"null", b'{"email": NaN}', b"{" * 200 + b"}" * 200],
)
async def test_a_body_that_is_not_a_json_object_is_refused(env: Env, raw: bytes) -> None:
    async with visitor(env.app) as http:
        response = await http.post(
            PATH, content=raw, headers={"content-type": "application/json", **BROWSER}
        )
    assert_error(response, 422, "invalid")
    assert await stored(env) == []


async def test_only_json_is_accepted(env: Env) -> None:
    async with visitor(env.app) as http:
        response = await http.post(
            PATH, content=b'{"email": "a@example.com"}', headers={"content-type": "text/plain"}
        )
        no_type = await http.post(PATH, content=b'{"email": "a@example.com"}')
        charset = await http.post(
            PATH,
            content=b'{"email": "ok@example.com"}',
            headers={"content-type": "Application/JSON; charset=utf-8"},
        )
    assert_error(response, 415, "unsupported_media_type")
    assert_error(no_type, 415, "unsupported_media_type")
    assert charset.status_code == 200
    assert [doc["email"] for doc in await stored(env)] == ["ok@example.com"]


async def test_a_body_over_the_cap_is_refused_declared_or_streamed(env: Env) -> None:
    padding = "x" * 5000
    async with visitor(env.app) as http:
        declared = await http.post(PATH, json=signup(workflow=padding), headers=BROWSER)

        async def chunks() -> AsyncIterator[bytes]:
            yield b'{"email": "big@example.com", "workflow": "'
            for _ in range(10):
                yield b"x" * 1000
            yield b'"}'

        streamed = await http.post(
            PATH, content=chunks(), headers={"content-type": "application/json", **BROWSER}
        )
        exact = await http.post(
            PATH,
            content=b'{"email": "ok@example.com", "workflow": "' + b"w" * 500 + b'"}',
            headers={"content-type": "application/json"},
        )
    assert_error(declared, 413, "too_large")
    assert_error(streamed, 413, "too_large")
    assert exact.status_code == 200
    assert [doc["email"] for doc in await stored(env)] == ["ok@example.com"]


async def test_the_honeypot_looks_successful_stores_nothing_and_costs_no_budget(env: Env) -> None:
    async with visitor(env.app) as http:
        for _ in range(8):
            trapped = await http.post(
                PATH, json=signup(website="  https://spam.example "), headers=BROWSER
            )
            assert trapped.status_code == 200 and trapped.json() == {"ok": True}
        assert await stored(env) == []
        for number in range(5):
            real = await http.post(
                PATH, json=signup(email=f"p{number}@example.com"), headers=BROWSER
            )
            assert real.status_code == 200


# --- the rate limit ----------------------------------------------------------------------------------------


async def test_five_signups_a_minute_from_one_address(env: Env) -> None:
    async with visitor(env.app, "198.51.100.9") as http:
        for number in range(5):
            ok = await http.post(PATH, json=signup(email=f"p{number}@example.com"), headers=BROWSER)
            assert ok.status_code == 200
        sixth = await http.post(PATH, json=signup(email="p5@example.com"), headers=BROWSER)
    assert_error(sixth, 429, "rate_limited")
    assert int(sixth.headers["retry-after"]) >= 1
    assert sixth.headers["access-control-allow-origin"] == LANDING
    assert len(await stored(env)) == 5
    async with visitor(env.app, "198.51.100.10") as other:
        elsewhere = await other.post(PATH, json=signup(email="p5@example.com"), headers=BROWSER)
    assert elsewhere.status_code == 200


async def test_a_mistyped_email_does_not_use_up_the_budget(env: Env) -> None:
    async with visitor(env.app) as http:
        for _ in range(12):
            bad = await http.post(PATH, json={"email": "oops"}, headers=BROWSER)
            assert bad.status_code == 422
        for number in range(5):
            ok = await http.post(PATH, json=signup(email=f"p{number}@example.com"), headers=BROWSER)
            assert ok.status_code == 200


async def test_the_budget_refills_with_time(env: Env) -> None:
    now = [1000.0]
    limited = replace(env.services, waitlist_limiter=RateLimiter(5, monotonic=lambda: now[0]))
    app = make_app(limited, waitlist.router)
    async with visitor(app) as http:
        for number in range(5):
            assert (
                await http.post(PATH, json={"email": f"p{number}@example.com"})
            ).status_code == 200
        refused = await http.post(PATH, json={"email": "late@example.com"})
        assert refused.status_code == 429
        now[0] += 12  # one more in 12 seconds: five a minute
        assert (await http.post(PATH, json={"email": "late@example.com"})).status_code == 200
        assert (await http.post(PATH, json={"email": "later@example.com"})).status_code == 429


async def test_the_limit_is_keyed_by_the_hash_not_the_address(env: Env) -> None:
    async with visitor(env.app, "192.0.2.50") as http:
        for number in range(5):
            await http.post(PATH, json={"email": f"p{number}@example.com"})
    keys = list(env.services.waitlist_limiter._buckets)
    assert keys == [hash_ip("192.0.2.50", SALT)]


# --- CORS: the landing origins, for this route only --------------------------------------------------------


async def test_a_preflight_from_a_landing_origin_is_answered(env: Env) -> None:
    async with visitor(env.app) as http:
        for origin in ORIGINS:
            response = await http.options(
                PATH,
                headers={
                    "origin": origin,
                    "access-control-request-method": "POST",
                    "access-control-request-headers": "content-type",
                },
            )
            assert response.status_code == 204 and response.content == b""
            assert response.headers["access-control-allow-origin"] == origin
            assert response.headers["access-control-allow-methods"] == "POST, OPTIONS"
            assert response.headers["access-control-allow-headers"] == "Content-Type"
            assert response.headers["access-control-max-age"] == "600"
            assert "Origin" in response.headers["vary"]


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "https://showbugai.com.evil.example",
        "http://showbugai.com",
        "https://showbugai.com:8443",
        "https://app.showbugai.com",
        "null",
        "",
        "*",
    ],
)
async def test_a_preflight_from_any_other_origin_is_given_no_permission(
    env: Env, origin: str
) -> None:
    async with visitor(env.app) as http:
        response = await http.options(PATH, headers={"origin": origin})
        none = await http.options(PATH)
    for answer in (response, none):
        assert answer.status_code == 204
        assert "access-control-allow-origin" not in answer.headers
        assert "access-control-allow-methods" not in answer.headers


async def test_every_answer_carries_the_origin_of_a_landing_page_and_no_other(env: Env) -> None:
    limited = replace(env.services, waitlist_limiter=RateLimiter(1))
    app = make_app(limited, waitlist.router)
    async with visitor(app) as http:
        ok = await http.post(PATH, json=signup(), headers=BROWSER)
        rate_limited = await http.post(PATH, json=signup(email="b@example.com"), headers=BROWSER)
        invalid = await http.post(PATH, json={"email": "x"}, headers=BROWSER)
        too_big = await http.post(PATH, json=signup(workflow="x" * 5000), headers=BROWSER)
        wrong_type = await http.post(
            PATH, content=b"{}", headers={**BROWSER, "content-type": "text/plain"}
        )
        trapped = await http.post(PATH, json=signup(website="spam"), headers=BROWSER)
        foreign = await http.post(
            PATH,
            json=signup(email="c@example.com"),
            headers={**BROWSER, "origin": "https://evil.example"},
        )
    answers = (ok, rate_limited, invalid, too_big, wrong_type, trapped)
    assert [answer.status_code for answer in answers] == [200, 429, 422, 413, 415, 200]
    for answer in answers:
        assert answer.headers["access-control-allow-origin"] == LANDING
        assert "Origin" in answer.headers["vary"]
    assert "access-control-allow-origin" not in foreign.headers


@pytest.mark.blocking_data_plane  # create_app builds the data plane's sqlite store, which blocks by design
async def test_the_real_app_leaves_this_preflight_to_the_route(env: Env) -> None:
    """`create_app` answers every other /api/v1 preflight from the projects' origins; this one is the route's."""
    app = create_app(env.services.settings)
    app.state.services = env.services
    app.state.sdk_keys = SdkKeys(env.services.mongo)
    async with visitor(app) as http:
        ours = await http.options(PATH, headers={"origin": LANDING})
        assert ours.status_code == 204
        assert ours.headers["access-control-allow-origin"] == LANDING
        assert ours.headers["access-control-allow-methods"] == "POST, OPTIONS"
        # No project allows this origin, so the data plane's own answer is unchanged: no permission.
        data_plane = await http.options("/api/v1/sessions", headers={"origin": LANDING})
        assert data_plane.headers["access-control-allow-origin"] == ""
        assert data_plane.headers["access-control-allow-methods"] == "GET, POST, PUT, OPTIONS"
        # And the route is mounted, and is not part of the machine API's document.
        signed_up = await http.post(PATH, json=signup(), headers=BROWSER)
        assert signed_up.status_code == 200
        document = (await http.get("/api/v1/openapi.json")).json()
        assert PATH not in document["paths"]
    assert len(await stored(env)) == 1


# --- configuration -----------------------------------------------------------------------------------------


async def test_without_a_database_or_salt_the_route_answers_503_and_stores_nothing(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    for gap in ({"waitlist_db": None}, {"waitlist_ip_salt": None}, {"waitlist_db": ""}):
        unset = replace(env.services, settings=replace(env.services.settings, **gap))
        async with visitor(make_app(unset, waitlist.router)) as http:
            response = await http.post(PATH, json=signup(), headers=BROWSER)
        assert_error(response, 503, "unavailable")
        assert int(response.headers["retry-after"]) >= 1
        assert response.headers["access-control-allow-origin"] == LANDING
    assert await stored(env) == []
    assert "WAITLIST_DB" in caplog.text and EMAIL not in caplog.text


def test_the_settings_default_to_local_values_in_development_and_to_nothing_in_a_deployment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Never the real apps/api/.env: it can hold live credentials.
    monkeypatch.setattr("app.config.load_dotenv", lambda *args, **kwargs: None)
    for name in ("WAITLIST_DB", "WAITLIST_IP_SALT", "WAITLIST_ALLOWED_ORIGINS"):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("APP_ENV", "development")
    dev = Settings.from_env()
    assert dev.waitlist_db == "showbug_waitlist_dev"
    assert dev.waitlist_ip_salt == "dev-only-salt"
    assert dev.waitlist_allowed_origins == ("http://localhost:3000", "http://localhost:3001")

    for environment in ("dev", "preprod", "production", "prod", "typo"):
        monkeypatch.setenv("APP_ENV", environment)
        deployed = Settings.from_env()
        assert deployed.waitlist_db is None and deployed.waitlist_ip_salt is None
        assert deployed.waitlist_allowed_origins == ()

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("WAITLIST_DB", " showbug ")
    monkeypatch.setenv("WAITLIST_IP_SALT", "  s3cret ")
    monkeypatch.setenv(
        "WAITLIST_ALLOWED_ORIGINS", " https://showbugai.com , ,https://www.showbugai.com,"
    )
    configured = Settings.from_env()
    assert configured.waitlist_db == "showbug" and configured.waitlist_ip_salt == "s3cret"
    assert configured.waitlist_allowed_origins == (
        "https://showbugai.com",
        "https://www.showbugai.com",
    )
    assert "s3cret" not in repr(configured)


async def test_origins_are_compared_in_normal_form_and_a_bad_entry_matches_nothing(
    env: Env,
) -> None:
    settings = replace(
        env.services.settings,
        waitlist_allowed_origins=(
            "HTTPS://ShowBugAI.com:443/",
            "showbugai.net",
            "https://*.example.com",
        ),
    )
    app = make_app(replace(env.services, settings=settings), waitlist.router)
    async with visitor(app) as http:
        good = await http.options(PATH, headers={"origin": "https://showbugai.com"})
        for origin in ("https://showbugai.net", "showbugai.net", "https://a.example.com"):
            bad = await http.options(PATH, headers={"origin": origin})
            assert "access-control-allow-origin" not in bad.headers
    assert good.headers["access-control-allow-origin"] == "https://showbugai.com"


# --- nothing personal is logged ----------------------------------------------------------------------------


def assert_nothing_personal_in(caplog: pytest.LogCaptureFixture) -> None:
    secrets_ = (EMAIL, "visitor.test", COMPANY.lower(), WORKFLOW.lower(), IP, "legacy@example.com")
    formatter = logging.Formatter()
    for record in caplog.records:
        text = formatter.format(record).lower()  # the message and any traceback
        for secret in secrets_:
            assert secret not in text, f"{record.name}: {secret!r} reached the log"


async def test_nothing_personal_is_logged_whatever_happens(
    env: Env, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What production writes (INFO and up, plus our own debugging). Not the driver's DEBUG command log,
    # which production never turns on and which quotes every document.
    caplog.set_level(logging.INFO)
    caplog.set_level(logging.DEBUG, logger="app")
    limited = replace(env.services, waitlist_limiter=RateLimiter(3))
    app = make_app(limited, waitlist.router)
    async with visitor(app) as http:
        await http.post(PATH, json=signup(), headers=BROWSER)  # stored
        await http.post(PATH, json=signup(), headers=BROWSER)  # a repeat
        await http.post(
            PATH, json=signup(role="ceo"), headers=BROWSER
        )  # invalid (pydantic quotes it)
        await http.post(PATH, json={"email": "visitor.test@@example.com"}, headers=BROWSER)
        await http.post(
            PATH,
            content=b'{"email": "visitor.test+tag@example.com", ',
            headers={"content-type": "application/json"},
        )
        await http.post(PATH, json=signup(website="spam"), headers=BROWSER)  # honeypot
        await http.post(PATH, json=signup(email="b@example.com"), headers=BROWSER)
        await http.post(PATH, json=signup(email="c@example.com"), headers=BROWSER)
        refused = await http.post(PATH, json=signup(), headers=BROWSER)  # rate limited
        assert refused.status_code == 429

    async def quoting_driver_error(*args: Any, **kwargs: Any) -> Any:
        # What a server says when it refuses a write: the whole command, document included.
        raise OperationFailure(
            f"not authorized on showbug to execute command {{ update: 'waitlist', "
            f"updates: [ {{ q: {{ email: '{EMAIL}' }}, u: {{ $setOnInsert: {{ company: '{COMPANY}' }} }} }} ] }}",
            code=13,
        )

    monkeypatch.setattr(AsyncCollection, "update_one", quoting_driver_error)
    async with visitor(make_app(env.services, waitlist.router), "198.51.100.77") as http:
        failed = await http.post(PATH, json=signup(), headers=BROWSER)
    assert_error(failed, 503, "unavailable")
    assert (
        EMAIL not in failed.text and COMPANY not in failed.text and "authorized" not in failed.text
    )
    assert any("OperationFailure" in record.getMessage() for record in caplog.records)
    assert_nothing_personal_in(caplog)


async def test_a_driver_error_that_quotes_the_document_is_reduced_to_its_class(
    mongo: Mongo, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def quoting_driver_error(*args: Any, **kwargs: Any) -> Any:
        raise OperationFailure(f"command failed for {{ email: '{EMAIL}' }}", code=13)

    monkeypatch.setattr(AsyncCollection, "update_one", quoting_driver_error)
    wl = mongo.waitlist(f"showbug_test_{secrets.token_hex(4)}_waitlist")
    with pytest.raises(Unavailable) as raised:
        await wl.add({"email": EMAIL})
    assert EMAIL not in str(raised.value) and "OperationFailure, code 13" in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__


# --- the data layer: the list and its one index ------------------------------------------------------------


@pytest_asyncio.fixture
async def listing(
    mongo: Mongo, raw_client: AsyncMongoClient[Any], created_databases: list[str]
) -> AsyncIterator[tuple[Any, Any, Any]]:
    """(the list, its driver collection, the database) in a database that has nothing in it yet."""
    name = f"showbug_test_{secrets.token_hex(4)}_waitlist"
    created_databases.append(name)
    yield mongo.waitlist(name), raw_client[name]["waitlist"], raw_client[name]


async def test_the_waitlist_never_shares_the_tenant_database(mongo: Mongo) -> None:
    for name in (mongo.db_name, mongo.db_name.upper(), f"  {mongo.db_name} ", "", "  "):
        with pytest.raises(TenancyViolation):
            mongo.waitlist(name)


async def test_add_says_whether_the_address_was_new(listing: tuple[Any, Any, Any]) -> None:
    wl, coll, _ = listing
    assert await wl.add({"email": "a@example.com", "submitCount": 1}) is True
    assert await wl.add({"email": "a@example.com", "submitCount": 9}) is False
    assert await wl.add({"email": "b@example.com", "submitCount": 1}) is True
    assert await coll.count_documents({}) == 2
    assert (await coll.find_one({"email": "a@example.com"}))["submitCount"] == 1


async def test_first_signups_that_race_leave_one_document_and_no_error(
    listing: tuple[Any, Any, Any],
) -> None:
    wl, coll, _ = listing
    await wl.ensure_indexes()
    results = await asyncio.gather(*(wl.add({"email": "race@example.com"}) for _ in range(12)))
    assert results.count(True) == 1 and results.count(False) == 11
    assert await coll.count_documents({}) == 1


async def test_the_unique_index_is_created_on_a_new_collection_and_only_once(
    listing: tuple[Any, Any, Any],
) -> None:
    wl, coll, _ = listing
    assert await wl.ensure_indexes() == "email index: created"
    assert await wl.ensure_indexes() == "email index: already there"
    info = await coll.index_information()
    assert info["email_1"]["unique"] is True and info["email_1"]["key"] == [("email", 1)]
    assert set(info) == {"_id_", "email_1"}


async def test_the_indexes_the_landing_page_made_are_left_exactly_as_they_were(
    listing: tuple[Any, Any, Any],
) -> None:
    wl, coll, db = listing
    # What the landing page's own code created on first use.
    await coll.create_index([("email", 1)], unique=True)
    await coll.create_index([("createdAt", -1)])
    await db["waitlist_hits"].create_index([("at", 1)], expireAfterSeconds=3600)
    await db["waitlist_hits"].create_index([("ipHash", 1), ("at", -1)])
    await coll.insert_one({"email": "kept@example.com", "submitCount": 3})
    before = (await coll.index_information(), await db["waitlist_hits"].index_information())
    assert await wl.ensure_indexes() == "email index: already there"
    assert (await coll.index_information(), await db["waitlist_hits"].index_information()) == before
    assert await coll.count_documents({}) == 1


async def test_addresses_listed_twice_stop_the_index_and_nothing_else_happens(
    listing: tuple[Any, Any, Any],
) -> None:
    wl, coll, _ = listing
    await coll.insert_many(
        [
            {"email": "twice@example.com", "n": 1},
            {"email": "twice@example.com", "n": 2},
            {"email": "also@example.com", "n": 1},
            {"email": "also@example.com", "n": 2},
            {"email": "also@example.com", "n": 3},
            {"email": "once@example.com", "n": 1},
        ]
    )
    before = await coll.find({}).sort([("email", 1), ("n", 1)]).to_list()
    for _ in range(2):
        report = await wl.ensure_indexes()
        assert report == (
            "email index: NOT created, 2 address(es) are listed more than once; nothing was changed"
        )
        assert "example.com" not in report
    assert set(await coll.index_information()) == {"_id_"}
    assert await coll.find({}).sort([("email", 1), ("n", 1)]).to_list() == before
    # The route still dedupes, by looking the address up: no index is needed for that.
    assert await wl.add({"email": "twice@example.com"}) is False
    assert await wl.add({"email": "new@example.com"}) is True
    assert await coll.count_documents({}) == 7


async def test_an_address_that_turns_up_twice_while_the_index_is_built_is_reported_not_raised(
    listing: tuple[Any, Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    wl, coll, _ = listing
    await coll.insert_many([{"email": "x@example.com"}, {"email": "x@example.com"}])

    async def nothing_repeated() -> int:
        return 0  # as if the duplicate arrived after the check

    monkeypatch.setattr(wl, "_repeated_addresses", nothing_repeated)
    report = await wl.ensure_indexes()
    assert report.startswith("email index: NOT created") and "x@example.com" not in report
    assert set(await coll.index_information()) == {"_id_"}
    assert await coll.count_documents({}) == 2


async def test_an_index_on_email_that_is_not_unique_is_not_replaced(
    listing: tuple[Any, Any, Any],
) -> None:
    wl, coll, _ = listing
    await coll.create_index([("email", 1)])
    await coll.insert_many([{"email": "x@example.com"}, {"email": "x@example.com"}])
    before = await coll.index_information()
    assert await wl.ensure_indexes() == "email index: there, but not unique; left as it is"
    assert await coll.index_information() == before


async def test_documents_without_an_address_count_as_repeats(listing: tuple[Any, Any, Any]) -> None:
    wl, coll, _ = listing
    await coll.insert_many([{"note": 1}, {"note": 2}])
    assert "NOT created, 1 address(es)" in await wl.ensure_indexes()


async def test_ensure_indexes_reduces_a_driver_error_to_its_class(
    listing: tuple[Any, Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    wl, _, _ = listing

    async def refused(*args: Any, **kwargs: Any) -> Any:
        raise OperationFailure(
            "not authorized on showbug to execute command { createIndexes: 'waitlist' }", code=13
        )

    monkeypatch.setattr(AsyncCollection, "create_index", refused)
    with pytest.raises(
        Unavailable, match=r"waitlist index check failed \(OperationFailure, code 13\)"
    ):
        await wl.ensure_indexes()


def test_the_route_is_not_a_machine_api_operation() -> None:
    # A route joins the OpenAPI document, the CLI and the MCP tools only by declaring an operation id.
    assert [route for route in waitlist.router.routes if getattr(route, "operation_id", None)] == []
    assert [getattr(route, "include_in_schema", True) for route in waitlist.router.routes] == [
        False,
        False,
    ]
