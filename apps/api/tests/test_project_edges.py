"""
Project and key edges (app/tenancy/projects.py) that test_dashboard_api.py does not reach: suspending a project
through the API stops its key and resuming brings it back, a refused change changes nothing, and the caps on
projects and active keys.

Widgets learn that a key was revoked or its project suspended through the key cache (app/tenancy/sdk_keys.py),
so within CACHE_SECONDS rather than at once, and what the API says about revoking a key has to say so.
"""

import dataclasses
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import World, project_doc

from app.ratelimit import RateLimiter
from app.state import Services
from app.tenancy.projects import MAX_ACTIVE_KEYS, MAX_PROJECTS
from app.tenancy.sdk_keys import CACHE_SECONDS, SdkKeys


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    roomy = dataclasses.replace(services, token_limiter=RateLimiter(1_000_000))
    async with api_client(make_platform_app(roomy)) as http:
        yield http


def _project(world: World) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}"


async def test_a_suspended_project_stops_its_key_and_resuming_brings_it_back(
    client: httpx.AsyncClient, services: Services, world: World
) -> None:
    now = [0.0]
    keys = SdkKeys(services.mongo, monotonic=lambda: now[0])
    owner = bearer(world.a.token)
    assert await keys.resolve(world.a.public_key) is not None

    suspended = await client.patch(_project(world), json={"status": "suspended"}, headers=owner)
    assert suspended.json()["status"] == "suspended"
    # Its people can still see it, and the dashboard lists it, to resume it.
    assert (await client.get(_project(world), headers=owner)).json()["status"] == "suspended"
    assert await keys.resolve(world.a.public_key) is not None  # remembered for a moment
    now[0] += CACHE_SECONDS + 1
    assert await keys.resolve(world.a.public_key) is None

    resumed = await client.patch(_project(world), json={"status": "active"}, headers=owner)
    assert resumed.json()["status"] == "active"
    now[0] += CACHE_SECONDS + 1
    assert await keys.resolve(world.a.public_key) is not None


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"name": "Renamed", "status": "deleting"}, "invalid_status"),
        ({"name": "Renamed", "status": ["active"]}, "invalid_status"),
        ({"name": "Renamed", "reviewRequired": "yes"}, "invalid"),
        ({"name": "Renamed", "colour": "red"}, "invalid"),
        ({}, "invalid"),
    ],
)
async def test_a_refused_project_change_changes_nothing(
    client: httpx.AsyncClient, world: World, change: dict[str, Any], code: str
) -> None:
    before = await world.raw["projects"].find_one({"_id": world.a.project_id})
    refused = await client.patch(_project(world), json=change, headers=bearer(world.a.token))
    assert_error(refused, 422, code)
    assert await world.raw["projects"].find_one({"_id": world.a.project_id}) == before
    assert await world.raw["audit_events"].count_documents({"action": "project.updated"}) == 0


async def test_an_org_with_as_many_projects_as_allowed_cannot_make_another(
    client: httpx.AsyncClient, world: World
) -> None:
    have = await world.raw["projects"].count_documents({"org_id": world.a.org_id})
    await world.raw["projects"].insert_many(
        [
            project_doc(world.a.org_id, f"prj_more{n}", status="suspended" if n % 2 else "active")
            for n in range(MAX_PROJECTS - have)
        ]
    )
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects",
        json={"name": "One too many"},
        headers=bearer(world.a.token),
    )
    assert_error(made, 409, "project_limit")  # a suspended project still counts


async def test_a_project_with_as_many_active_keys_as_allowed_needs_one_revoked_first(
    client: httpx.AsyncClient, world: World
) -> None:
    owner = bearer(world.a.token)
    url = f"{_project(world)}/keys"
    listed = (await client.get(url, headers=owner)).json()["keys"]
    for n in range(MAX_ACTIVE_KEYS - len(listed)):
        made = await client.post(url, json={"label": f"Key {n}"}, headers=owner)
        assert made.status_code == 201, made.text
    assert_error(
        await client.post(url, json={"label": "One more"}, headers=owner), 409, "key_limit"
    )

    revoked = await client.delete(f"{url}/{listed[0]['id']}", headers=owner)
    assert revoked.status_code == 200, revoked.text
    assert (await client.post(url, json={"label": "One more"}, headers=owner)).status_code == 201


@pytest.mark.parametrize("key_id", ["key_nothere", "not-an-id!"])
async def test_revoking_a_key_that_is_not_there_is_not_found(
    client: httpx.AsyncClient, world: World, key_id: str
) -> None:
    gone = await client.delete(f"{_project(world)}/keys/{key_id}", headers=bearer(world.a.token))
    assert_error(gone, 404, "not_found")


async def test_what_the_api_says_about_revoking_a_key_matches_the_key_cache(
    client: httpx.AsyncClient,
) -> None:
    document = (await client.get("/api/v1/openapi.json")).json()
    [revoke] = [
        op
        for path in document["paths"].values()
        for op in path.values()
        if isinstance(op, dict) and op.get("operationId") == "revokeProjectKey"
    ]
    assert "at once" not in revoke["description"]
    assert f"within {CACHE_SECONDS} seconds" in revoke["description"]
