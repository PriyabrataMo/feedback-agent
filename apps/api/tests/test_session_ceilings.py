"""
What stops a public key being a blank cheque for realtime AI spend: one client address's hourly slots, the
organisation's daily ceiling and the platform's. A page can forge an Origin and copy a key, but not the address
the server saw or a limit the server counts.

The app is the real one (`create_app`) over a real replica set. The data plane's session store is sqlite and
blocks by design (app/sessions.py), hence the marker.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import ScriptedRealtime, bearer, sdk_headers
from fastapi import FastAPI
from tenancy_kit import NOW, ManualClock, Tenant, World

from app.main import create_app
from app.ratelimit import address_key, hash_ip
from app.state import Services
from app.tenancy.sdk_keys import SdkKeys

ORIGIN = "https://app.example.com"
pytestmark = pytest.mark.blocking_data_plane


def build_app(services: Services, realtime: ScriptedRealtime, **settings: Any) -> FastAPI:
    app = create_app(replace(services.settings, **settings), realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    return app


@pytest_asyncio.fixture
async def app(services: Services, realtime: ScriptedRealtime) -> AsyncIterator[FastAPI]:
    app = build_app(services, realtime)
    yield app
    await app.state.reaper.aclose()


@asynccontextmanager
async def caller(app: FastAPI, address: str = "203.0.113.9") -> AsyncIterator[httpx.AsyncClient]:
    """A client whose requests reach the app from `address`, as the socket (or Caddy) reports it."""
    transport = httpx.ASGITransport(app=app, client=(address, 4321))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def project_with_key(client: httpx.AsyncClient, tenant: Tenant, **limits: int) -> str:
    made = await client.post(
        f"/api/v1/orgs/{tenant.org_id}/projects",
        json={"name": "Checkout", "allowedOrigins": [ORIGIN]},
        headers=bearer(tenant.token),
    )
    assert made.status_code == 201, made.text
    if limits:
        patched = await client.patch(
            f"/api/v1/orgs/{tenant.org_id}/projects/{made.json()['id']}",
            json={"limits": limits},
            headers=bearer(tenant.token),
        )
        assert patched.status_code == 200, patched.text
    return str(made.json()["keys"][0]["publicKey"])


async def start(client: httpx.AsyncClient, key: str) -> httpx.Response:
    return await client.post("/api/v1/sessions", json={}, headers=sdk_headers(key, origin=ORIGIN))


async def sessions_of(world: World, org_id: str) -> int:
    return await world.raw["sessions"].count_documents({"org_id": org_id})


# --- one client address ---------------------------------------------------------------------------


async def test_one_address_gets_its_projects_hourly_slots_and_no_more(
    app: FastAPI, world: World
) -> None:
    async with caller(app) as client:
        key = await project_with_key(client, world.a, max_sessions_per_ip_hour=2)
        assert [(await start(client, key)).status_code for _ in range(2)] == [201, 201]
        refused = await start(client, key)
        assert refused.status_code == 429 and refused.json() == {"error": "ip_limited"}
        assert refused.headers["access-control-allow-origin"] == ORIGIN  # the widget can read why
    async with caller(app, "198.51.100.7") as other:
        assert (await start(other, key)).status_code == 201  # another address has its own slots

    rows = await world.raw["usage_counters"].find({"kind": "ip_hour"}).to_list(None)
    assert sorted(row["count"] for row in rows) == [1, 2]
    assert all(
        "203.0.113.9" not in row["subject"] for row in rows
    )  # only a hash of the address is kept
    assert all(
        row["expires_at"] == NOW + timedelta(hours=2) for row in rows
    )  # the TTL index drops them


async def test_the_slots_come_back_in_the_next_hour(
    app: FastAPI, world: World, clock: ManualClock
) -> None:
    async with caller(app) as client:
        key = await project_with_key(client, world.a, max_sessions_per_ip_hour=1)
        assert (await start(client, key)).status_code == 201
        assert (await start(client, key)).status_code == 429
        clock.advance(hours=1)
        assert (await start(client, key)).status_code == 201


async def test_a_project_that_allows_no_starts_per_address_allows_none(
    app: FastAPI, world: World
) -> None:
    async with caller(app) as client:
        key = await project_with_key(client, world.a, max_sessions_per_ip_hour=0)
        assert (await start(client, key)).json() == {"error": "ip_limited"}
    assert await world.raw["usage_counters"].count_documents({"kind": "ip_hour"}) == 0


async def test_the_slots_belong_to_one_project(app: FastAPI, world: World) -> None:
    async with caller(app) as client:
        first = await project_with_key(client, world.a, max_sessions_per_ip_hour=1)
        second = await project_with_key(client, world.a, max_sessions_per_ip_hour=1)
        assert (await start(client, first)).status_code == 201
        assert (await start(client, first)).status_code == 429
        assert (await start(client, second)).status_code == 201


async def test_an_ipv6_address_stands_for_its_network(app: FastAPI, world: World) -> None:
    async with caller(app, "2001:db8:1:2::1") as one:
        key = await project_with_key(one, world.a, max_sessions_per_ip_hour=2)
        assert (await start(one, key)).status_code == 201
    async with caller(app, "2001:db8:1:2:ffff:ffff:ffff:ffff") as same_network:
        assert (await start(same_network, key)).status_code == 201
        assert (await start(same_network, key)).status_code == 429
    async with caller(app, "2001:db8:1:3::1") as elsewhere:
        assert (await start(elsewhere, key)).status_code == 201


async def test_an_address_is_kept_as_a_hash_salted_with_the_waitlists_salt_or_else_the_storage_secret(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    """One secret (WAITLIST_IP_SALT, when it is set) salts the hash of an address; without it DEV_STORAGE_SECRET does."""
    address = "203.0.113.9"
    fallback = services.settings.dev_storage_secret
    for salt, secret in ((None, fallback), ("a-long-random-salt", "a-long-random-salt")):
        await world.raw["usage_counters"].delete_many({"kind": "ip_hour"})
        app = build_app(services, realtime, environment="production", ip_hash_salt=salt)
        async with caller(app, address) as client:
            key = await project_with_key(client, world.a, max_sessions_per_ip_hour=1)
            assert (await start(client, key)).status_code == 201
        await app.state.reaper.aclose()
        [row] = await world.raw["usage_counters"].find({"kind": "ip_hour"}).to_list(None)
        assert row["subject"] == hash_ip(address_key(address), f"sessions:{secret}")


async def test_this_machine_is_exempt_in_development_and_not_in_production(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    development = build_app(services, realtime)
    production = build_app(services, realtime, environment="production")
    async with caller(development, "127.0.0.1") as client:
        key = await project_with_key(client, world.a, max_sessions_per_ip_hour=1)
        assert [(await start(client, key)).status_code for _ in range(3)] == [201] * 3
    async with caller(production, "127.0.0.1") as client:
        key = await project_with_key(client, world.a, max_sessions_per_ip_hour=1)
        assert [(await start(client, key)).status_code for _ in range(2)] == [201, 429]


# --- the organisation and the platform ---------------------------------------------------------------


async def test_an_organisations_day_has_a_ceiling_across_its_projects(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    already = await sessions_of(world, world.a.org_id)
    app = build_app(services, realtime, org_daily_sessions=already + 3)
    async with caller(app) as client:
        first = await project_with_key(client, world.a)
        second = await project_with_key(client, world.a)
        theirs = await project_with_key(client, world.b)
        assert (await start(client, first)).status_code == 201
        assert (await start(client, second)).status_code == 201
        assert (await start(client, first)).status_code == 201
        # The fourth, from any of its projects, is the organisation's ceiling, not the project's.
        for key in (first, second):
            refused = await start(client, key)
            assert refused.status_code == 429 and refused.json() == {"error": "org_daily_limit"}
        assert (
            await start(client, theirs)
        ).status_code == 201  # another organisation is unaffected
    assert await sessions_of(world, world.a.org_id) == already + 3  # a refusal leaves no session


async def test_the_platform_has_one_ceiling_for_every_organisation(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    already = await world.raw["sessions"].count_documents({})
    app = build_app(services, realtime, platform_daily_sessions=already + 2)
    async with caller(app) as client:
        a = await project_with_key(client, world.a)
        b = await project_with_key(client, world.b)
        assert (await start(client, a)).status_code == 201
        assert (await start(client, b)).status_code == 201
        for key in (a, b):
            refused = await start(client, key)
            assert refused.status_code == 503 and refused.json() == {"error": "capacity"}
    assert await world.raw["sessions"].count_documents({}) == already + 2


async def test_a_ceiling_of_zero_closes_the_gate(
    services: Services, realtime: ScriptedRealtime, world: World
) -> None:
    async with caller(build_app(services, realtime, platform_daily_sessions=0)) as client:
        key = await project_with_key(client, world.a)
        assert (await start(client, key)).status_code == 503
    async with caller(build_app(services, realtime, org_daily_sessions=0)) as client:
        key = await project_with_key(client, world.a)
        assert (await start(client, key)).status_code == 429


async def test_the_ceilings_count_the_last_24_hours_and_the_refusals_use_no_slot(
    services: Services, realtime: ScriptedRealtime, world: World, clock: ManualClock
) -> None:
    already = await sessions_of(world, world.a.org_id)
    app = build_app(services, realtime, org_daily_sessions=already + 1)
    async with caller(app) as client:
        key = await project_with_key(client, world.a, max_sessions_per_ip_hour=1)
        assert (await start(client, key)).status_code == 201
        for _ in range(3):  # refused by the ceiling: the address keeps its (spent) slot count
            assert (await start(client, key)).json() == {"error": "org_daily_limit"}
        slot = await world.raw["usage_counters"].find_one({"kind": "ip_hour"})
        assert slot is not None and slot["count"] == 1
        clock.advance(
            hours=25
        )  # the seeded sessions, and the first one, are now more than a day old
        assert (await start(client, key)).status_code == 201


async def test_the_project_limits_still_answer_first(app: FastAPI, world: World) -> None:
    async with caller(app) as client:
        key = await project_with_key(client, world.a, max_sessions_per_hour=1)
        assert (await start(client, key)).status_code == 201
        refused = await start(client, key)
        assert refused.status_code == 429 and refused.json() == {"error": "rate_limited"}
