"""
A project's allowed origins, one at a time. `PATCH allowedOrigins` replaces the whole list, which is a
read-modify-write race for two agents; these endpoints change the list inside a transaction instead. Each
call is idempotent by nature (adding what is there, or removing what is not, changes nothing and logs nothing).
"""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import World, add_member

from app.state import Services


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def origins_url(world: World, project: str | None = None) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/projects/{project or world.a.project_id}/origins"


async def stored(world: World, project: str | None = None) -> list[str]:
    row = await world.raw["projects"].find_one({"_id": project or world.a.project_id})
    return row["allowed_origins"]


async def test_list_add_and_remove(client: httpx.AsyncClient, world: World):
    url, auth = origins_url(world), bearer(world.a.token)
    listed = await client.get(url, headers=auth)
    assert listed.json() == {"origins": [world.a.origin]}
    added = await client.post(url, json={"origin": "https://www.example.com"}, headers=auth)
    assert added.status_code == 200
    assert added.json() == {"origins": [world.a.origin, "https://www.example.com"]}
    assert await stored(world) == [world.a.origin, "https://www.example.com"]
    removed = await client.delete(url, params={"origin": world.a.origin}, headers=auth)
    assert removed.status_code == 200 and removed.json() == {"origins": ["https://www.example.com"]}
    assert await stored(world) == ["https://www.example.com"]


async def test_origins_are_normalised_and_deduplicated(client: httpx.AsyncClient, world: World):
    url, auth = origins_url(world), bearer(world.a.token)
    await client.post(url, json={"origin": "HTTPS://App.Example.com:443/"}, headers=auth)
    again = await client.post(url, json={"origin": "https://app.example.com"}, headers=auth)
    assert again.json()["origins"] == [world.a.origin, "https://app.example.com"]
    port = await client.post(url, json={"origin": "http://localhost:3000"}, headers=auth)
    assert port.json()["origins"][-1] == "http://localhost:3000"
    removed = await client.delete(url, params={"origin": "HTTPS://APP.example.com/"}, headers=auth)
    assert "https://app.example.com" not in removed.json()["origins"]


async def test_adding_what_is_there_and_removing_what_is_not_change_and_log_nothing(
    client: httpx.AsyncClient, world: World
):
    url, auth = origins_url(world), bearer(world.a.token)
    before = await world.raw["audit_events"].count_documents({"action": "project.updated"})
    again = await client.post(url, json={"origin": world.a.origin}, headers=auth)
    absent = await client.delete(url, params={"origin": "https://never.example"}, headers=auth)
    assert again.json() == absent.json() == {"origins": [world.a.origin]}
    assert await world.raw["audit_events"].count_documents({"action": "project.updated"}) == before
    await client.post(url, json={"origin": "https://one.example"}, headers=auth)
    event = await world.raw["audit_events"].find_one(
        {"action": "project.updated", "meta.added": "https://one.example"}
    )
    assert event["meta"]["fields"] == ["allowedOrigins"]
    assert event["project_id"] == world.a.project_id and event["actor"]["id"] == world.a.user_id


@pytest.mark.parametrize(
    "origin",
    [
        "app.example.com",
        "https://app.example.com/path",
        "https://*.example.com",
        "ftp://example.com",
        "https://",
        "null",
        "",
        None,
        7,
        ["https://a.example"],
        "https://exa mple.com",
    ],
)
async def test_a_bad_origin_is_refused_and_changes_nothing(
    client: httpx.AsyncClient, world: World, origin: object
):
    url, auth = origins_url(world), bearer(world.a.token)
    assert_error(
        await client.post(url, json={"origin": origin}, headers=auth), 422, "invalid_origins"
    )
    if isinstance(origin, str):
        assert_error(
            await client.delete(url, params={"origin": origin}, headers=auth),
            422,
            "invalid_origins",
        )
    assert await stored(world) == [world.a.origin]


async def test_removing_needs_an_origin_to_remove(client: httpx.AsyncClient, world: World):
    response = await client.delete(origins_url(world), headers=bearer(world.a.token))
    assert_error(response, 422, "invalid")
    assert await stored(world) == [world.a.origin]


async def test_a_project_holds_at_most_fifty_origins(client: httpx.AsyncClient, world: World):
    url, auth = origins_url(world), bearer(world.a.token)
    full = [f"https://site{n}.example" for n in range(50)]
    await world.raw["projects"].update_one(
        {"_id": world.a.project_id}, {"$set": {"allowed_origins": full}}
    )
    refused = await client.post(url, json={"origin": "https://one.too.many"}, headers=auth)
    assert_error(refused, 422, "invalid_origins")
    assert await stored(world) == full
    assert (await client.post(url, json={"origin": full[0]}, headers=auth)).status_code == 200


async def test_simultaneous_adds_all_land(client: httpx.AsyncClient, world: World):
    """The reason these endpoints exist: PATCH-the-whole-list loses all but one of these."""
    url, auth = origins_url(world), bearer(world.a.token)
    wanted = [f"https://agent{n}.example" for n in range(12)]
    answers = await asyncio.gather(
        *(client.post(url, json={"origin": o}, headers=auth) for o in wanted)
    )
    assert {a.status_code for a in answers} == {200}
    assert sorted(await stored(world)) == sorted([world.a.origin, *wanted])


async def test_only_the_projects_own_org_reaches_it(client: httpx.AsyncClient, world: World):
    url = origins_url(world)
    assert_error(await client.get(url, headers=bearer(world.b.token)), 404, "not_found")
    assert_error(
        await client.post(url, json={"origin": "https://x.example"}, headers=bearer(world.b.token)),
        404,
        "not_found",
    )
    missing = origins_url(world, "prj_nope")
    assert_error(await client.get(missing, headers=bearer(world.a.token)), 404, "not_found")
    other_orgs_project = origins_url(world, world.b.project_id)
    assert_error(
        await client.get(other_orgs_project, headers=bearer(world.a.token)), 404, "not_found"
    )
    assert await stored(world, world.b.project_id) == [world.b.origin]


async def test_roles_and_scopes(client: httpx.AsyncClient, world: World):
    url = origins_url(world)
    viewer = await add_member(world.raw, world.a, "viewer")
    assert (await client.get(url, headers=bearer(viewer.token))).status_code == 200
    denied = await client.post(
        url, json={"origin": "https://x.example"}, headers=bearer(viewer.token)
    )
    assert_error(denied, 403, "forbidden")
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "reader", "scopes": ["projects:read"]},
        headers=bearer(world.a.token),
    )
    reader = made.json()["token"]
    assert (await client.get(url, headers=bearer(reader))).status_code == 200
    assert_error(
        await client.post(url, json={"origin": "https://x.example"}, headers=bearer(reader)),
        403,
        "insufficient_scope",
    )
    assert_error(
        await client.delete(url, params={"origin": world.a.origin}, headers=bearer(reader)),
        403,
        "insufficient_scope",
    )
    assert await stored(world) == [world.a.origin]


async def test_a_token_that_changes_origins_is_named_in_the_audit_log(
    client: httpx.AsyncClient, world: World
):
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "writer", "scopes": ["projects:write"]},
        headers=bearer(world.a.token),
    )
    secret, token_id = made.json()["token"], made.json()["id"]
    await client.post(
        origins_url(world), json={"origin": "https://agent.example"}, headers=bearer(secret)
    )
    event = await world.raw["audit_events"].find_one({"meta.added": "https://agent.example"})
    assert event["via"] == {"type": "api_token", "id": token_id}


async def test_patch_still_replaces_the_whole_list(client: httpx.AsyncClient, world: World):
    patched = await client.patch(
        f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}",
        json={"allowedOrigins": ["https://only.example"]},
        headers=bearer(world.a.token),
    )
    assert patched.status_code == 200
    assert await stored(world) == ["https://only.example"]
