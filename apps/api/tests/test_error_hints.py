"""
What an agent needs to fix a refused request: `field`, `allowed` and `requiredScope` in the error body. They come
from the code (a table), from the raise site (when it knows better) and, for the framework's own checks of query
parameters, from the operation's schema in the OpenAPI document. None of it ever contains what the client sent.
"""

import json
from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import World, add_member

from app.api_errors import error_response
from app.error_hints import HINTS, hint_for
from app.error_messages import MESSAGES
from app.integrations import webhook
from app.state import Services
from app.tenancy import limits, scopes
from app.tenancy.dashboard_auth import ROLES


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


# --- the table ---------------------------------------------------------------------------------------


def test_the_table_agrees_with_what_the_application_enforces():
    assert HINTS["invalid_role"][1] == list(ROLES)
    assert HINTS["invalid_events"][1] == list(webhook.EVENTS)
    assert HINTS["invalid_scopes"][1] == sorted(scopes.SCOPES)
    ranges = HINTS["invalid_limits"][1]
    assert set(ranges) == set(limits.LIMIT_KEYS)
    for name, bounds in ranges.items():
        assert bounds == {
            "min": getattr(limits.FLOORS, name),
            "max": getattr(limits.CEILINGS, name),
        }


def test_every_hint_is_for_a_code_that_has_a_sentence_and_the_fixable_ones_have_one():
    assert set(HINTS) <= set(MESSAGES)
    # What an agent can fix by changing its own input has a hint; a refusal about our state has none.
    assert {
        "invalid_role",
        "invalid_scopes",
        "invalid_expiry",
        "invalid_retention",
        "invalid_limits",
        "invalid_origins",
        "invalid_name",
        "invalid_label",
        "invalid_email",
        "invalid_events",
        "invalid_kind",
        "invalid_repo",
        "invalid_status",
        "invalid_cursor",
        "invalid_idempotency_key",
        "invalid_url",
    } <= set(HINTS)


def test_a_code_without_a_hint_has_none():
    assert hint_for("not_found") == (None, None)
    assert hint_for("invalid_role")[0] == "role"


# --- checks the routes make by hand ------------------------------------------------------------------


async def test_a_bad_role_says_which_roles_exist(client: httpx.AsyncClient, world: World):
    response = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/invites",
        json={"email": "a@b.example", "role": "emperor"},
        headers=bearer(world.a.token),
    )
    assert_error(response, 422, "invalid_role", field="role", allowed=list(ROLES))
    assert "emperor" not in response.text


async def test_limits_outside_the_range_say_the_range(client: httpx.AsyncClient, world: World):
    base = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}"
    response = await client.patch(
        base, json={"limits": {"max_session_seconds": 5}}, headers=bearer(world.a.token)
    )
    assert_error(response, 422, "invalid_limits", field="limits")
    allowed = response.json()["error"]["allowed"]
    assert allowed["max_session_seconds"] == {"min": 30, "max": 600}


async def test_a_bad_project_status_names_the_two(client: httpx.AsyncClient, world: World):
    base = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}"
    response = await client.patch(base, json={"status": "deleted"}, headers=bearer(world.a.token))
    assert_error(response, 422, "invalid_status", field="status", allowed=["active", "suspended"])


async def test_a_name_that_is_too_long_says_how_long_it_may_be(
    client: httpx.AsyncClient, world: World
):
    response = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects",
        json={"name": "x" * 121},
        headers=bearer(world.a.token),
    )
    assert_error(response, 422, "invalid_name", field="name", allowed={"maxLength": 120})
    token = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "x" * 81, "scopes": ["org:read"]},
        headers=bearer(world.a.token),
    )
    assert_error(
        token, 422, "invalid_name", field="name", allowed={"maxLength": 80}
    )  # the raise site knew


async def test_a_bad_expiry_or_scope_list_says_what_is_allowed(
    client: httpx.AsyncClient, world: World
):
    base = f"/api/v1/orgs/{world.a.org_id}/tokens"
    expiry = await client.post(
        base,
        json={"name": "x", "scopes": ["org:read"], "expiresInDays": 999},
        headers=bearer(world.a.token),
    )
    assert_error(
        expiry, 422, "invalid_expiry", field="expiresInDays", allowed={"min": 1, "max": 365}
    )
    unknown = await client.post(
        base, json={"name": "x", "scopes": ["root:all"]}, headers=bearer(world.a.token)
    )
    assert_error(unknown, 422, "invalid_scopes", field="scopes", allowed=sorted(scopes.SCOPES))
    assert "root:all" not in unknown.text


async def test_a_token_that_lacks_a_scope_is_told_which_one(
    client: httpx.AsyncClient, world: World
):
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": ["projects:read"]},
        headers=bearer(world.a.token),
    )
    secret = made.json()["token"]
    response = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects", json={"name": "x"}, headers=bearer(secret)
    )
    assert_error(response, 403, "insufficient_scope", requiredScope="projects:write")
    assert "`projects:write`" in response.json()["error"]["message"]
    viewer = await add_member(world.raw, world.a, "viewer")
    role = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects", json={"name": "x"}, headers=bearer(viewer.token)
    )
    assert_error(role, 403, "forbidden")
    assert "requiredScope" not in role.json()["error"]  # a role is not a scope


# --- the framework's own checks of query parameters --------------------------------------------------


async def test_a_query_parameter_that_is_not_one_of_the_choices_says_the_choices(
    client: httpx.AsyncClient, world: World
):
    response = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/sessions",
        params={"status": "bogus"},
        headers=bearer(world.a.token),
    )
    assert_error(response, 422, "invalid", field="status", allowed=["active", "ended", "abandoned"])
    message = response.json()["error"]["message"]
    assert message == "`status` must be one of: active, ended, abandoned."
    assert "bogus" not in response.text


async def test_a_number_out_of_range_says_the_range_and_a_non_number_says_whole_number(
    client: httpx.AsyncClient, world: World
):
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    for value in ("0", "100000", "-3"):
        response = await client.get(url, params={"limit": value}, headers=bearer(world.a.token))
        assert_error(response, 422, "invalid", field="limit", allowed={"min": 1, "max": 200})
        assert (
            response.json()["error"]["message"] == "`limit` must be a whole number from 1 to 200."
        )
    word = await client.get(url, params={"limit": "many"}, headers=bearer(world.a.token))
    assert_error(word, 422, "invalid", field="limit")
    assert "whole number" in word.json()["error"]["message"] and "many" not in word.text


async def test_a_date_that_is_not_a_date_says_the_format_and_a_text_that_is_too_long_the_length(
    client: httpx.AsyncClient, world: World
):
    url = f"/api/v1/orgs/{world.a.org_id}/sessions"
    when = await client.get(url, params={"from": "yesterday"}, headers=bearer(world.a.token))
    assert_error(when, 422, "invalid", field="from")
    assert "ISO 8601" in when.json()["error"]["message"] and "yesterday" not in when.text
    text = await client.get(url, params={"q": "x" * 101}, headers=bearer(world.a.token))
    assert_error(text, 422, "invalid", field="q", allowed={"maxLength": 100})


async def test_a_missing_required_parameter_is_named(client: httpx.AsyncClient, world: World):
    response = await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/origins",
        headers=bearer(world.a.token),
    )
    assert_error(response, 422, "invalid", field="origin")
    assert response.json()["error"]["message"] == "`origin` is required."


def test_the_widgets_data_plane_keeps_its_flat_error():
    flat = error_response(422, "invalid", flat=True, field="status", allowed=["a"], message="x")
    assert json.loads(flat.body) == {"error": "invalid"}


async def test_the_single_origin_endpoints_name_the_origin_parameter(
    client: httpx.AsyncClient, world: World
):
    base = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/origins"
    response = await client.post(
        base, json={"origin": "https://app.example.com/path"}, headers=bearer(world.a.token)
    )
    assert_error(response, 422, "invalid_origins", field="origin")
    assert response.json()["error"]["allowed"]["format"] == "scheme://host[:port], no path"
    # The whole-list update names the list instead.
    listed = await client.patch(
        base.rsplit("/", 1)[0], json={"allowedOrigins": ["nope"]}, headers=bearer(world.a.token)
    )
    assert_error(listed, 422, "invalid_origins", field="allowedOrigins")
    assert listed.json()["error"]["allowed"]["maxItems"] == 50
