"""
`GET /orgs/{org}/projects/{project}/install`: the code that installs the widget, for an agent or the CLI, and
`/me`'s account of where Showbug lives. The snippets are the dashboard's (apps/web/src/lib/snippets.ts): a person who
copies one from the project page and an agent that asks get the same text.
"""

import dataclasses
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import World, add_member

from app.state import Services
from app.tenancy.install import snippets


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def install(world: World, **query: str) -> tuple[str, dict[str, str]]:
    return f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/install", query


async def get_install(
    client: httpx.AsyncClient, world: World, token: str | None = None, **query: str
):
    path, params = install(world, **query)
    return await client.get(path, params=params, headers=bearer(token or world.a.token))


async def token_with(client: httpx.AsyncClient, world: World, *names: str) -> str:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": list(names)},
        headers=bearer(world.a.token),
    )
    return made.json()["token"]


async def test_the_answer_has_the_snippets_the_parts_and_this_servers_addresses(
    client: httpx.AsyncClient, world: World
):
    response = await get_install(client, world)
    body = response.json()
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert body["projectId"] == world.a.project_id
    assert body["framework"] == "html" and body["snippet"] == body["html"]
    assert body["publicKey"] == world.a.public_key and body["keyId"].startswith("key_")
    # The web origin is the configured one; the API origin is the one this request arrived on.
    assert body["loaderUrl"] == "http://localhost:3000/sdk/loader.js"
    assert body["apiUrl"] == "http://test"
    assert body["docsUrl"] == "http://localhost:3000/docs/install"
    assert body["allowedOrigins"] == [world.a.origin]
    assert body == snippets_for(body)  # html, nextjs and react are exactly the shared templates
    assert (
        f'data-key="{world.a.public_key}"' in body["html"]
        and 'data-api="http://test"' in body["html"]
    )
    assert "next/script" in body["nextjs"] and "document.createElement" in body["react"]


def snippets_for(body: dict) -> dict:
    return {**body, **snippets(body["loaderUrl"], body["apiUrl"], body["publicKey"])}


@pytest.mark.parametrize(
    ("framework", "field"), [("html", "html"), ("next-app", "nextjs"), ("react", "react")]
)
async def test_the_framework_chooses_which_snippet_is_the_snippet(
    client: httpx.AsyncClient, world: World, framework: str, field: str
):
    body = (await get_install(client, world, framework=framework)).json()
    assert body["framework"] == framework and body["snippet"] == body[field]
    assert body["html"] and body["nextjs"] and body["react"]  # all three always come


async def test_a_configured_public_api_url_wins_over_the_request(services: Services, world: World):
    settings = dataclasses.replace(services.settings, public_api_url="https://api.example.com")
    app = make_platform_app(dataclasses.replace(services, settings=settings))
    async with api_client(app) as client:
        body = (await get_install(client, world)).json()
    assert body["apiUrl"] == "https://api.example.com"
    assert 'data-api="https://api.example.com"' in body["html"]


async def test_a_given_key_is_used_and_a_revoked_or_unknown_one_is_refused(
    client: httpx.AsyncClient, world: World
):
    base = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/keys"
    made = (await client.post(base, json={"label": "Second"}, headers=bearer(world.a.token))).json()
    chosen = (await get_install(client, world, key=made["id"])).json()
    assert chosen["publicKey"] == made["publicKey"] and chosen["keyId"] == made["id"]
    # Without a key id it is the oldest active one.
    assert (await get_install(client, world)).json()["publicKey"] == world.a.public_key
    await client.delete(f"{base}/{made['id']}", headers=bearer(world.a.token))
    assert_error(await get_install(client, world, key=made["id"]), 404, "not_found")
    assert_error(await get_install(client, world, key="key_nothing"), 404, "not_found")


async def test_a_project_without_an_active_key_has_nothing_to_install(
    client: httpx.AsyncClient, world: World
):
    await world.raw["project_keys"].update_many(
        {"project_id": world.a.project_id}, {"$set": {"status": "revoked"}}
    )
    assert_error(await get_install(client, world), 409, "no_active_key")


async def test_who_may_ask(client: httpx.AsyncClient, world: World):
    viewer = await add_member(world.raw, world.a, "viewer")
    assert (await get_install(client, world, viewer.token)).status_code == 200
    reader = await token_with(client, world, "projects:read")
    assert (await get_install(client, world, reader)).status_code == 200
    narrow = await token_with(client, world, "sessions:read")
    assert_error(
        await get_install(client, world, narrow),
        403,
        "insufficient_scope",
        requiredScope="projects:read",
    )
    assert_error(await get_install(client, world, world.b.token), 404, "not_found")  # not a member
    path, _ = install(world)
    assert_error(await client.get(path), 401, "unauthenticated")
    foreign = f"/api/v1/orgs/{world.a.org_id}/projects/{world.b.project_id}/install"
    assert_error(await client.get(foreign, headers=bearer(world.a.token)), 404, "not_found")


async def test_an_unknown_framework_says_which_are_allowed(client: httpx.AsyncClient, world: World):
    response = await get_install(client, world, framework="vue")
    assert_error(response, 422, "invalid", field="framework", allowed=["html", "next-app", "react"])
    assert "vue" not in response.text  # what was sent is never echoed


async def test_me_says_where_things_are_and_what_a_token_can_really_do(
    client: httpx.AsyncClient, world: World
):
    me = (await client.get("/api/v1/me", headers=bearer(world.a.token))).json()
    assert me["apiUrl"] == "http://test" and me["dashboardUrl"] == "http://localhost:3000"
    assert me["loaderUrl"] == "http://localhost:3000/sdk/loader.js"
    assert me["docsUrl"] == "http://localhost:3000/docs" and "token" not in me
    # A token that was given `projects:write` is told it can read projects too: the reads work, so say so.
    writer = await token_with(client, world, "projects:write", "sessions:read")
    scopes = (await client.get("/api/v1/me", headers=bearer(writer))).json()["token"]["scopes"]
    assert scopes == ["projects:read", "projects:write", "sessions:read"]


def test_the_dashboards_snippets_and_the_apis_are_the_same_text():
    """The web's `snippets()` is the other copy; this fails when the two drift apart."""
    source = Path(__file__).resolve().parents[3] / "apps/web/src/lib/snippets.ts"
    if not source.exists():
        pytest.skip("the web app is not in this checkout")
    found = re.search(
        r"html: `(?P<html>.*?)`,\n\s+next: `(?P<next>.*?)`,\n\s+react: `(?P<react>.*?)`,\n\s+\} satisfies",
        source.read_text(),
        re.DOTALL,
    )
    assert found, "snippets.ts is not shaped the way this test reads it"
    loader, api, key = "https://web.test/sdk/loader.js", "https://api.test", "pk_test_key"

    def filled(text: str) -> str:
        return (
            text.replace("${loaderUrl}", loader)
            .replace("${apiUrl}", api)
            .replace("${publicKey}", key)
        )

    mine = snippets(loader, api, key)
    assert filled(found["html"]) == mine["html"]
    assert filled(found["next"]) == mine["nextjs"]
    assert filled(found["react"]) == mine["react"]
