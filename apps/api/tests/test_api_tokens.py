"""
API tokens: the machine credential. An owner or admin makes one in the dashboard, hands it to a CLI, CI or an AI
agent, and it can then do what its scopes and its creator's role allow, in one org, until it expires or is revoked.

Each rule has a test that tries to break it: from another org, from a role that is too low, with a scope the
token lacks, after it expired or was revoked, and after its creator lost their role or their seat. The scope
matrix is generated from the OpenAPI document, so the scope an operation documents is the scope it enforces.
"""

import dataclasses
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from pymongo.errors import WriteError
from tenancy_kit import NOW, ManualClock, World, add_member, sha

from app.db import TenancyViolation
from app.ratelimit import RateLimiter
from app.state import Services
from app.tenancy import scopes, tokens

ORG = "/api/v1/orgs/{org}"


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


async def make_token(
    client: httpx.AsyncClient,
    world: World,
    *,
    scopes_: tuple[str, ...] = ("projects:read",),
    name: str = "CI deploy",
    days: int | None = None,
    session: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """A token made the way the dashboard makes one: a signed-in owner (or `session`) posts it."""
    body: dict[str, Any] = {"name": name, "scopes": list(scopes_)}
    if days is not None:
        body["expiresInDays"] = days
    response = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens", json=body, headers=session or bearer(world.a.token)
    )
    assert response.status_code == 201, response.text
    made = response.json()
    return made["token"], made


# --- the secret ---------------------------------------------------------------------------------------


async def test_a_token_is_shown_once_and_stored_only_as_a_hash(
    client: httpx.AsyncClient, world: World
):
    secret, made = await make_token(client, world, scopes_=("sessions:read", "projects:read"))
    assert tokens.well_formed(tokens.API, secret) and secret.startswith("sbp_")
    assert made["hint"] == secret[-4:] and made["status"] == "active"
    assert made["scopes"] == ["projects:read", "sessions:read"]  # sorted, whatever order was asked
    assert made["createdBy"] == world.a.user_id
    assert made["expiresAt"].startswith("2040-02-14T12:00:00")  # the 30-day default
    row = await world.raw["api_tokens"].find_one({"_id": made["id"]})
    assert row["token_hash"] == sha(secret) == tokens.hash_token(secret)
    assert secret not in json.dumps(row, default=str)
    # Nothing that reads the token back, or records the change, holds the secret.
    listed = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/tokens", headers=bearer(world.a.token)
    )
    assert listed.status_code == 200 and secret not in listed.text
    assert [t["id"] for t in listed.json()["tokens"]] == [made["id"]]
    assert "token" not in listed.json()["tokens"][0]
    assert [s["name"] for s in listed.json()["scopes"]] == list(scopes.SCOPES)
    audit = [json.dumps(r, default=str) async for r in world.raw["audit_events"].find({})]
    assert not any(secret in line for line in audit)


async def test_creating_a_token_is_audited(client: httpx.AsyncClient, world: World):
    _, made = await make_token(client, world, name="Agent", scopes_=("audit:read",))
    event = await world.raw["audit_events"].find_one({"action": "token.created"})
    assert event["actor"] == {"type": "user", "id": world.a.user_id}
    assert event["target"] == {"token_id": made["id"]}
    assert event["meta"]["name"] == "Agent" and event["meta"]["scopes"] == ["audit:read"]
    assert "via" not in event  # a person made it, through the dashboard


# --- who may make, list and revoke tokens -------------------------------------------------------------


@pytest.mark.parametrize("role", ["viewer", "member"])
async def test_only_owners_and_admins_manage_tokens(
    client: httpx.AsyncClient, world: World, role: str
):
    low = await add_member(world.raw, world.a, role)
    base = f"/api/v1/orgs/{world.a.org_id}/tokens"
    _, made = await make_token(client, world)
    for response in (
        await client.get(base, headers=bearer(low.token)),
        await client.post(
            base, json={"name": "x", "scopes": ["org:read"]}, headers=bearer(low.token)
        ),
        await client.delete(f"{base}/{made['id']}", headers=bearer(low.token)),
    ):
        assert_error(response, 403, "forbidden")
    assert await world.raw["api_tokens"].count_documents({}) == 1


async def test_an_admin_manages_tokens(client: httpx.AsyncClient, world: World):
    admin = await add_member(world.raw, world.a, "admin")
    secret, made = await make_token(client, world, session=bearer(admin.token))
    assert made["createdBy"] == admin.user_id
    revoked = await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/tokens/{made['id']}", headers=bearer(admin.token)
    )
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    assert secret


async def test_a_token_can_never_make_list_or_revoke_tokens(
    client: httpx.AsyncClient, world: World
):
    secret, made = await make_token(client, world, scopes_=tuple(scopes.SCOPES))
    base = f"/api/v1/orgs/{world.a.org_id}/tokens"
    for response in (
        await client.get(base, headers=bearer(secret)),
        await client.post(base, json={"name": "x", "scopes": ["org:read"]}, headers=bearer(secret)),
        await client.delete(f"{base}/{made['id']}", headers=bearer(secret)),
    ):
        assert_error(response, 403, "session_required")
    assert await world.raw["api_tokens"].count_documents({}) == 1


async def test_tokens_of_another_org_do_not_exist(client: httpx.AsyncClient, world: World):
    _, made = await make_token(client, world)
    base = f"/api/v1/orgs/{world.b.org_id}/tokens"
    assert_error(await client.get(base, headers=bearer(world.a.token)), 404, "not_found")
    assert_error(
        await client.delete(f"{base}/{made['id']}", headers=bearer(world.a.token)), 404, "not_found"
    )
    foreign = await client.delete(
        f"{base}/{made['id']}", headers=bearer(world.b.token)
    )  # bravo's owner, alpha's token id
    assert_error(foreign, 404, "not_found")
    row = await world.raw["api_tokens"].find_one({"_id": made["id"]})
    assert row["status"] == "active"


# --- asking for a token ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"name": "x", "scopes": None}, "invalid_scopes"),
        ({"name": "x"}, "invalid_scopes"),
        ({"name": "x", "scopes": []}, "invalid_scopes"),
        ({"name": "x", "scopes": ["projects"]}, "invalid_scopes"),
        ({"name": "x", "scopes": ["admin:everything"]}, "invalid_scopes"),
        ({"name": "x", "scopes": "projects:read"}, "invalid_scopes"),
        ({"name": "x", "scopes": [1]}, "invalid_scopes"),
        ({"name": "x", "scopes": ["projects:read", {"a": 1}]}, "invalid_scopes"),
        ({"scopes": ["org:read"]}, "invalid_name"),
        ({"name": "", "scopes": ["org:read"]}, "invalid_name"),
        ({"name": "  ", "scopes": ["org:read"]}, "invalid_name"),
        ({"name": "x" * 81, "scopes": ["org:read"]}, "invalid_name"),
        ({"name": 7, "scopes": ["org:read"]}, "invalid_name"),
        ({"name": "x", "scopes": ["org:read"], "expiresInDays": 0}, "invalid_expiry"),
        ({"name": "x", "scopes": ["org:read"], "expiresInDays": 366}, "invalid_expiry"),
        ({"name": "x", "scopes": ["org:read"], "expiresInDays": "7"}, "invalid_expiry"),
        ({"name": "x", "scopes": ["org:read"], "expiresInDays": True}, "invalid_expiry"),
        ({"name": "x", "scopes": ["org:read"], "expiresInDays": 1.5}, "invalid_expiry"),
        ({"name": "x", "scopes": ["org:read"], "expiresInDays": -1}, "invalid_expiry"),
    ],
)
async def test_a_bad_token_request_is_refused_and_makes_nothing(
    client: httpx.AsyncClient, world: World, body: dict[str, Any], code: str
):
    response = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens", json=body, headers=bearer(world.a.token)
    )
    assert_error(response, 422, code)
    assert await world.raw["api_tokens"].count_documents({}) == 0


async def test_scopes_repeats_are_dropped_and_the_limits_of_expiry_are_allowed(
    client: httpx.AsyncClient, world: World
):
    _, one = await make_token(client, world, scopes_=("org:read", "org:read", "org:write"), days=1)
    _, year = await make_token(client, world, days=365)
    assert one["scopes"] == ["org:read", "org:write"]
    assert one["expiresAt"].startswith("2040-01-16T12:00:00")
    assert year["expiresAt"].startswith("2041-01-14T12:00:00")


async def test_the_active_token_limit_counts_only_live_tokens(
    client: httpx.AsyncClient, world: World, clock: ManualClock
):
    from app.tenancy.api_tokens import MAX_ACTIVE_TOKENS

    def row(n: int, **over: Any) -> dict[str, Any]:
        return {
            "_id": f"tok_fill{n:04d}",
            "org_id": world.a.org_id,
            "user_id": world.a.user_id,
            "name": f"t{n}",
            "token_hash": sha(f"filler-{n}"),
            "hint": "abcd",
            "scopes": ["org:read"],
            "status": "active",
            "created_at": NOW,
            "expires_at": NOW + timedelta(days=5),
            **over,
        }

    dead = [
        row(900, status="revoked"),
        row(901, expires_at=NOW + timedelta(hours=1)),
    ]
    await world.raw["api_tokens"].insert_many([row(n) for n in range(MAX_ACTIVE_TOKENS - 1)] + dead)
    clock.advance(hours=2)  # the second dead row has expired by now
    base = f"/api/v1/orgs/{world.a.org_id}/tokens"
    body = {"name": "one more", "scopes": ["org:read"]}
    assert (await client.post(base, json=body, headers=bearer(world.a.token))).status_code == 201
    assert_error(
        await client.post(base, json=body, headers=bearer(world.a.token)), 409, "token_limit"
    )


# --- using one ---------------------------------------------------------------------------------------


async def test_a_token_authenticates_and_me_describes_it(client: httpx.AsyncClient, world: World):
    secret, made = await make_token(client, world, scopes_=("audit:read",), name="Agent")
    me = await client.get("/api/v1/me", headers=bearer(secret))
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["id"] == world.a.user_id
    assert [org["id"] for org in body["orgs"]] == [world.a.org_id]
    assert body["token"]["id"] == made["id"] and body["token"]["name"] == "Agent"
    assert body["token"]["scopes"] == ["audit:read"]
    assert body["token"]["expiresAt"] == made["expiresAt"]
    session_me = await client.get("/api/v1/me", headers=bearer(world.a.token))
    assert "token" not in session_me.json()
    # The owner's token is told the role it can act as, not the one its creator holds.
    assert session_me.json()["orgs"][0]["role"] == "owner"
    assert body["orgs"][0]["role"] == "admin"
    org_reader, _ = await make_token(client, world, scopes_=("org:read",))
    org = await client.get(f"/api/v1/orgs/{world.a.org_id}", headers=bearer(org_reader))
    assert org.json()["role"] == "admin"


async def test_me_says_where_showbug_lives_for_the_cli_to_install_the_widget(
    client: httpx.AsyncClient, world: World, services: Services
):
    secret, _ = await make_token(client, world, scopes_=("org:read",))
    body = (await client.get("/api/v1/me", headers=bearer(secret))).json()
    web = services.settings.dashboard_base_url.rstrip("/")
    assert body["loaderUrl"] == f"{web}/sdk/loader.js"
    assert body["dashboardUrl"] == web and body["docsUrl"] == f"{web}/docs"
    assert body["apiUrl"].startswith("http") and not body["apiUrl"].endswith("/")


async def test_the_install_snippet_carries_the_newest_live_key_and_needs_keys_read(
    client: httpx.AsyncClient, world: World, services: Services
):
    secret, _ = await make_token(client, world, scopes_=("keys:write",))
    keys = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/keys"
    url = keys.removesuffix("/keys") + "/install"
    newest = (await client.post(keys, json={"label": "web"}, headers=bearer(secret))).json()
    body = (await client.get(url, headers=bearer(secret))).json()
    web = services.settings.dashboard_base_url.rstrip("/")
    assert body["keyId"] == newest["id"] and body["publicKey"] == newest["publicKey"]
    assert body["loaderUrl"] == f"{web}/sdk/loader.js"
    assert f'data-key="{newest["publicKey"]}"' in body["html"] and body["html"].endswith(
        "</script>"
    )
    assert 'strategy="afterInteractive"' in body["nextApp"]
    # every key revoked: say so, so the caller knows to make one
    for key in (await client.get(keys, headers=bearer(secret))).json()["keys"]:
        await client.delete(f"{keys}/{key['id']}", headers=bearer(secret))
    assert_error(await client.get(url, headers=bearer(secret)), 409, "no_active_key")
    reader, _ = await make_token(client, world, scopes_=("projects:read",))
    assert_error(await client.get(url, headers=bearer(reader)), 403, "insufficient_scope")


async def test_a_user_in_two_orgs_sees_only_the_tokens_org(client: httpx.AsyncClient, world: World):
    await world.raw["memberships"].insert_one(
        {
            "_id": "mem_both",
            "org_id": world.b.org_id,
            "user_id": world.a.user_id,
            "role": "owner",
            "created_at": NOW,
        }
    )
    secret, _ = await make_token(client, world, scopes_=tuple(scopes.SCOPES))
    as_user = await client.get("/api/v1/me", headers=bearer(world.a.token))
    as_token = await client.get("/api/v1/me", headers=bearer(secret))
    assert {o["id"] for o in as_user.json()["orgs"]} == {world.a.org_id, world.b.org_id}
    assert [o["id"] for o in as_token.json()["orgs"]] == [world.a.org_id]
    # The user could reach bravo; their token cannot, and bravo looks exactly like an org that is not there.
    assert (
        await client.get(f"/api/v1/orgs/{world.b.org_id}", headers=bearer(world.a.token))
    ).status_code == 200
    assert_error(
        await client.get(f"/api/v1/orgs/{world.b.org_id}", headers=bearer(secret)), 404, "not_found"
    )
    assert_error(
        await client.get("/api/v1/orgs/org_nope", headers=bearer(secret)), 404, "not_found"
    )


async def test_unknown_expired_and_revoked_tokens_are_one_answer(
    client: httpx.AsyncClient, world: World, clock: ManualClock
):
    revoked, made = await make_token(client, world, name="gone")
    await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/tokens/{made['id']}", headers=bearer(world.a.token)
    )
    expiring, _ = await make_token(client, world, name="short", days=1)
    clock.advance(days=2)
    unknown = tokens.new_token(tokens.API)
    answers = [
        await client.get("/api/v1/me", headers=bearer(secret))
        for secret in (unknown, revoked, expiring)
    ]
    for answer in answers:
        assert_error(answer, 401, "unauthenticated")
    assert len({answer.text for answer in answers}) == 1


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Bearer sbp_short",
        "Bearer sbp_" + "!" * 43,
        "Bearer sbp_" + "a" * 44,
        "Bearer xyz_" + "a" * 43,
        "Basic abc",
        "sbp_" + "a" * 43,
    ],
)
async def test_malformed_credentials_are_unauthenticated(
    client: httpx.AsyncClient, authorization: str | None
):
    headers = {} if authorization is None else {"Authorization": authorization}
    assert_error(await client.get("/api/v1/me", headers=headers), 401, "unauthenticated")


async def test_revoking_stops_a_token_at_once_and_repeating_it_changes_nothing(
    client: httpx.AsyncClient, world: World
):
    secret, made = await make_token(client, world)
    base = f"/api/v1/orgs/{world.a.org_id}"
    assert (await client.get(f"{base}/projects", headers=bearer(secret))).status_code == 200
    first = await client.delete(f"{base}/tokens/{made['id']}", headers=bearer(world.a.token))
    assert first.status_code == 200
    assert first.json()["status"] == "revoked" and first.json()["revokedAt"] is not None
    assert_error(
        await client.get(f"{base}/projects", headers=bearer(secret)), 401, "unauthenticated"
    )
    again = await client.delete(f"{base}/tokens/{made['id']}", headers=bearer(world.a.token))
    assert again.status_code == 200 and again.json() == first.json()
    assert await world.raw["audit_events"].count_documents({"action": "token.revoked"}) == 1
    assert_error(
        await client.delete(f"{base}/tokens/tok_unknown", headers=bearer(world.a.token)),
        404,
        "not_found",
    )


async def test_a_token_stops_at_its_expiry_and_the_list_says_so(
    client: httpx.AsyncClient, world: World, clock: ManualClock
):
    secret, made = await make_token(client, world, days=1)
    clock.advance(hours=23, minutes=59)
    assert (await client.get("/api/v1/me", headers=bearer(secret))).status_code == 200
    clock.advance(minutes=2)
    assert_error(await client.get("/api/v1/me", headers=bearer(secret)), 401, "unauthenticated")
    listed = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/tokens", headers=bearer(world.a.token)
    )
    assert [(t["id"], t["status"]) for t in listed.json()["tokens"]] == [(made["id"], "expired")]


async def test_a_disabled_user_cannot_use_their_tokens(client: httpx.AsyncClient, world: World):
    secret, _ = await make_token(client, world)
    await world.raw["users"].update_one({"_id": world.a.user_id}, {"$set": {"status": "disabled"}})
    assert_error(await client.get("/api/v1/me", headers=bearer(secret)), 401, "unauthenticated")


async def test_a_suspended_org_refuses_its_tokens_like_its_people(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, scopes_=("org:read",))
    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"status": "suspended"}})
    url = f"/api/v1/orgs/{world.a.org_id}"
    assert_error(await client.get(url, headers=bearer(secret)), 403, "org_suspended")
    assert_error(await client.get(url, headers=bearer(world.a.token)), 403, "org_suspended")


async def test_last_use_is_stamped_at_most_once_a_minute(
    client: httpx.AsyncClient, world: World, clock: ManualClock
):
    secret, made = await make_token(client, world)

    async def stamped() -> Any:
        return (await world.raw["api_tokens"].find_one({"_id": made["id"]})).get("last_used_at")

    assert await stamped() is None
    await client.get("/api/v1/me", headers=bearer(secret))
    first = await stamped()
    assert first == NOW
    clock.advance(seconds=30)
    await client.get("/api/v1/me", headers=bearer(secret))
    assert await stamped() == first
    clock.advance(seconds=31)
    await client.get("/api/v1/me", headers=bearer(secret))
    assert await stamped() == NOW + timedelta(seconds=61)
    listed = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/tokens", headers=bearer(world.a.token)
    )
    assert listed.json()["tokens"][0]["lastUsedAt"].startswith("2040-01-15T12:01:01")


# --- scopes --------------------------------------------------------------------------------------------


async def test_a_scope_allows_only_what_it_names_and_write_implies_read(
    client: httpx.AsyncClient, world: World
):
    reader, _ = await make_token(client, world, scopes_=("projects:read",))
    writer, _ = await make_token(client, world, scopes_=("projects:write",))
    base = f"/api/v1/orgs/{world.a.org_id}/projects"
    new = {"name": "From a token"}
    assert (await client.get(base, headers=bearer(reader))).status_code == 200
    assert_error(
        await client.post(base, json=new, headers=bearer(reader)), 403, "insufficient_scope"
    )
    assert (await client.get(base, headers=bearer(writer))).status_code == 200  # write implies read
    created = await client.post(base, json=new, headers=bearer(writer))
    assert created.status_code == 201, created.text
    # projects:write does not open anything else: not keys, not members, not the audit log.
    for url in (
        f"{base}/{world.a.project_id}/keys",
        f"/api/v1/orgs/{world.a.org_id}/members",
        f"/api/v1/orgs/{world.a.org_id}/audit",
    ):
        assert_error(await client.get(url, headers=bearer(writer)), 403, "insufficient_scope")


def _fill(path: str, world: World) -> str:
    values = {
        "org_id": world.a.org_id,
        "project_id": world.a.project_id,
        "user_id": "usr_nobody",
        "invite_id": "inv_nobody",
        "key_id": "key_nobody",
        "token_id": "tok_nobody",
        "destination_id": "dst_nobody",
        "connection_id": "con_nobody",
        "delivery_id": "dlv_nobody",
        "session_id": "ses_nobody",
        "view_id": "viw_nobody",
        "comment_id": "cmt_nobody",
        "provider": "linear",
    }
    return path.format(**values)


async def _operations(client: httpx.AsyncClient) -> list[tuple[str, str, dict[str, Any]]]:
    doc = (await client.get("/api/v1/openapi.json")).json()
    return [
        (method.upper(), path, op)
        for path, item in doc["paths"].items()
        for method, op in item.items()
    ]


async def test_every_operation_enforces_the_scope_it_documents(
    client: httpx.AsyncClient, world: World
):
    """
    The OpenAPI document says which scope each operation needs (`x-required-scope`). For every operation: a
    token with every OTHER scope is refused with 403 insufficient_scope, a token with exactly the documented
    scope gets past the gate, and an operation the document calls session-only refuses a token of every scope.
    """
    everything = set(scopes.SCOPES)
    operations = await _operations(client)
    assert len(operations) >= 40
    # One token per case, made once: an org holds at most 50 active tokens.
    all_scopes, _ = await make_token(client, world, scopes_=tuple(scopes.SCOPES))
    exact: dict[str, str] = {}
    without: dict[str, str] = {}
    for scope in sorted({op["x-required-scope"] for _, _, op in operations} - {None}):
        exact[scope], _ = await make_token(client, world, scopes_=(scope,))
        others = everything - {scope, scope.split(":")[0] + ":write"}
        without[scope], _ = await make_token(client, world, scopes_=tuple(sorted(others)))
    checked = 0
    for method, path, op in operations:
        needed = op["x-required-scope"]
        url = _fill(path, world)
        if method == "DELETE" and path.endswith("/origins"):
            url += "?origin=https://x.example"
        sends: dict[str, Any] = {"json": {}} if method in ("POST", "PATCH", "PUT") else {}
        if needed is None:
            response = await client.request(method, url, headers=bearer(all_scopes), **sends)
            if op.get("x-session-only"):
                assert_error(response, 403, "session_required")
            else:  # `getMe`: any valid credential
                assert response.status_code == 200, op["operationId"]
            continue
        assert needed in everything, (op["operationId"], needed)
        refused = await client.request(method, url, headers=bearer(without[needed]), **sends)
        assert_error(refused, 403, "insufficient_scope")
        allowed = await client.request(method, url, headers=bearer(exact[needed]), **sends)
        assert allowed.status_code not in (401, 403), (op["operationId"], allowed.text)
        checked += 1
    assert checked >= 35


# --- how far a token reaches -------------------------------------------------------------------------


async def test_a_token_never_touches_owners_even_for_an_owners_token(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, scopes_=("members:write", "members:read"))
    other = await add_member(world.raw, world.a, "owner", "second")
    member = await add_member(world.raw, world.a, "member")
    base = f"/api/v1/orgs/{world.a.org_id}"
    invite = await client.post(
        f"{base}/invites", json={"email": "new@x.example", "role": "owner"}, headers=bearer(secret)
    )
    assert_error(invite, 403, "owner_required")
    promote = await client.patch(
        f"{base}/members/{member.user_id}", json={"role": "owner"}, headers=bearer(secret)
    )
    assert_error(promote, 403, "owner_required")
    demote = await client.patch(
        f"{base}/members/{other.user_id}", json={"role": "viewer"}, headers=bearer(secret)
    )
    assert_error(demote, 403, "owner_required")
    remove = await client.delete(f"{base}/members/{other.user_id}", headers=bearer(secret))
    assert_error(remove, 403, "owner_required")
    # The same owner, signed in, may do all of it; and the token still does what an admin does.
    session_promote = await client.patch(
        f"{base}/members/{member.user_id}", json={"role": "owner"}, headers=bearer(world.a.token)
    )
    assert session_promote.status_code == 200
    as_admin = await client.patch(
        f"{base}/members/{member.user_id}", json={"role": "viewer"}, headers=bearer(secret)
    )
    assert_error(
        as_admin, 403, "owner_required"
    )  # it is an owner now, so the token cannot touch it
    invited = await client.post(
        f"{base}/invites", json={"email": "ok@x.example", "role": "member"}, headers=bearer(secret)
    )
    assert invited.status_code == 201


async def test_an_owners_token_cannot_remove_the_owner_who_made_it(
    client: httpx.AsyncClient, world: World
):
    """Leaving is removing yourself, so through an owner's token it would be a token removing an owner."""
    # A second owner, or the answer would be "the last owner cannot leave".
    await add_member(world.raw, world.a, "owner", "second")
    secret, made = await make_token(client, world, scopes_=("members:write",))
    base = f"/api/v1/orgs/{world.a.org_id}/members"
    assert_error(
        await client.delete(f"{base}/{world.a.user_id}", headers=bearer(secret)),
        403,
        "owner_required",
    )
    seat = {"org_id": world.a.org_id, "user_id": world.a.user_id}
    assert (await world.raw["memberships"].find_one(seat))["role"] == "owner"
    assert (await world.raw["api_tokens"].find_one({"_id": made["id"]}))["status"] == "active"
    assert await world.raw["audit_events"].count_documents({"action": "member.left"}) == 0
    # An admin's token still removes the admin who made it, and the owner still leaves at a browser.
    admin = await add_member(world.raw, world.a, "admin")
    theirs, _ = await make_token(
        client, world, scopes_=("members:write",), session=bearer(admin.token)
    )
    left = await client.delete(f"{base}/{admin.user_id}", headers=bearer(theirs))
    assert left.status_code == 204, left.text
    gone = await client.delete(f"{base}/{world.a.user_id}", headers=bearer(world.a.token))
    assert gone.status_code == 204, gone.text
    assert await world.raw["memberships"].find_one(seat) is None


async def test_a_tokens_power_follows_its_creators_current_role(
    client: httpx.AsyncClient, world: World
):
    admin = await add_member(world.raw, world.a, "admin")
    secret, _ = await make_token(
        client, world, scopes_=("projects:write",), session=bearer(admin.token)
    )
    base = f"/api/v1/orgs/{world.a.org_id}/projects"
    assert (
        await client.post(base, json={"name": "while an admin"}, headers=bearer(secret))
    ).status_code == 201
    await world.raw["memberships"].update_one(
        {"org_id": world.a.org_id, "user_id": admin.user_id}, {"$set": {"role": "viewer"}}
    )
    assert_error(
        await client.post(base, json={"name": "as a viewer"}, headers=bearer(secret)),
        403,
        "forbidden",
    )
    assert (
        await client.get(base, headers=bearer(secret))
    ).status_code == 200  # a viewer still reads


async def test_removing_a_member_revokes_their_tokens_with_them(
    client: httpx.AsyncClient, world: World
):
    admin = await add_member(world.raw, world.a, "admin")
    first, a = await make_token(client, world, session=bearer(admin.token), name="one")
    second, b = await make_token(client, world, session=bearer(admin.token), name="two")
    mine, own = await make_token(client, world, name="the owner's")
    base = f"/api/v1/orgs/{world.a.org_id}"
    removed = await client.delete(f"{base}/members/{admin.user_id}", headers=bearer(world.a.token))
    assert removed.status_code == 204
    rows = {r["_id"]: r async for r in world.raw["api_tokens"].find({})}
    assert rows[a["id"]]["status"] == rows[b["id"]]["status"] == "revoked"
    assert rows[a["id"]]["revoked_by"] == world.a.user_id
    assert rows[own["id"]]["status"] == "active"
    event = await world.raw["audit_events"].find_one({"action": "member.removed"})
    assert event["meta"] == {"tokens_revoked": 2}
    for secret in (first, second):
        assert_error(await client.get("/api/v1/me", headers=bearer(secret)), 401, "unauthenticated")
    assert (await client.get("/api/v1/me", headers=bearer(mine))).status_code == 200


# --- accountability ----------------------------------------------------------------------------------


async def test_what_a_token_changes_is_attributed_to_it(client: httpx.AsyncClient, world: World):
    secret, made = await make_token(client, world, scopes_=("projects:write", "audit:read"))
    base = f"/api/v1/orgs/{world.a.org_id}"
    made_project = await client.post(
        f"{base}/projects", json={"name": "Agent made"}, headers=bearer(secret)
    )
    by_hand = await client.post(
        f"{base}/projects", json={"name": "Person made"}, headers=bearer(world.a.token)
    )
    assert made_project.status_code == by_hand.status_code == 201
    events = (await client.get(f"{base}/audit", headers=bearer(secret))).json()["events"]
    created = [
        e for e in events if e["action"] == "project.created" and e["meta"]
    ]  # not the seeded one
    via = {e["meta"]["name"]: e["via"] for e in created}
    assert via == {
        "Agent made": {"type": "api_token", "id": made["id"]},
        "Person made": None,
    }
    assert {e["actor"]["id"] for e in created} == {world.a.user_id}


# --- the data layer ---------------------------------------------------------------------------------


async def test_the_lookup_door_finds_a_token_by_its_hash_and_nothing_else(
    client: httpx.AsyncClient, world: World
):
    secret, made = await make_token(client, world)
    door = world.mongo.system("api_token_lookup").coll("api_tokens")
    found = await door.find_one({"token_hash": tokens.hash_token(secret)})
    assert found is not None and found["_id"] == made["id"]
    assert "token_hash" not in found  # the hash is matched, never handed back
    assert await door.find_one({"token_hash": "0" * 64}) is None
    with pytest.raises(TenancyViolation):
        await door.find_one({})  # no scanning
    with pytest.raises(TenancyViolation):
        await door.find_one({"token_hash": {"$gt": ""}})  # no reading the hash bit by bit
    with pytest.raises(TenancyViolation):
        await door.find({"token_hash": sha(secret)}, limit=5)  # `find` is not granted
    with pytest.raises(TenancyViolation):
        await door.delete_one({"token_hash": sha(secret)})
    with pytest.raises(TenancyViolation):
        await door.update_one({"token_hash": sha(secret)}, {"$set": {"scopes": ["org:write"]}})
    with pytest.raises(TenancyViolation):
        await door.update_one({"token_hash": sha(secret)}, {"$set": {"org_id": world.b.org_id}})


async def test_an_org_scope_cannot_read_or_forge_a_token_hash(
    client: httpx.AsyncClient, world: World
):
    secret, made = await make_token(client, world)
    org = world.mongo.org(world.a.org)
    row = await org.coll("api_tokens").find_one({"_id": made["id"]})
    assert "token_hash" not in row
    with pytest.raises(TenancyViolation):
        await org.coll("api_tokens").find_one({"token_hash": {"$regex": "^a"}})
    with pytest.raises(TenancyViolation):
        await org.coll("api_tokens").update_one(
            {"_id": made["id"]}, {"$set": {"scopes": ["org:write"]}}
        )
    other = world.mongo.org(world.b.org)
    assert await other.coll("api_tokens").find_one({"_id": made["id"]}) is None
    assert secret


@pytest.mark.parametrize(
    "bad",
    [
        {"token_hash": "not-a-hash"},
        {"token_hash": "A" * 64},
        {"scopes": []},
        {"scopes": ["projects"]},
        {"scopes": ["projects:read", 1]},
        {"status": "paused"},
        {"hint": ""},
        {"name": ""},
        {"org_id": "bad id"},
        {"expires_at": "tomorrow"},
    ],
)
async def test_the_database_itself_refuses_a_malformed_token_row(world: World, bad: dict[str, Any]):
    good = {
        "_id": "tok_valid",
        "org_id": world.a.org_id,
        "user_id": world.a.user_id,
        "name": "ok",
        "token_hash": sha("x"),
        "hint": "abcd",
        "scopes": ["org:read"],
        "status": "active",
        "created_at": NOW,
        "expires_at": NOW + timedelta(days=1),
    }
    await world.raw["api_tokens"].insert_one(good)
    await world.raw["api_tokens"].delete_one({"_id": "tok_valid"})
    with pytest.raises(WriteError):
        await world.raw["api_tokens"].insert_one({**good, **bad})


# --- rate limit --------------------------------------------------------------------------------------


async def test_each_token_has_its_own_rate_limit_and_says_where_it_stands(
    services: Services, world: World
):
    now = [1000.0]
    limited = dataclasses.replace(services, token_limiter=RateLimiter(3, monotonic=lambda: now[0]))
    async with api_client(make_platform_app(limited)) as client:
        first, _ = await make_token(client, world)
        second, _ = await make_token(client, world)  # a session call: not limited
        url = "/api/v1/me"
        answers = [await client.get(url, headers=bearer(first)) for _ in range(3)]
        assert [a.status_code for a in answers] == [200, 200, 200]
        assert [a.headers["ratelimit-remaining"] for a in answers] == ["2", "1", "0"]
        assert all(a.headers["ratelimit-limit"] == "3" for a in answers)
        refused = await client.get(url, headers=bearer(first))
        assert_error(refused, 429, "rate_limited")
        assert refused.headers["retry-after"] == "20"  # one request per 20 s at 3 a minute
        assert refused.headers["ratelimit-remaining"] == "0"
        # Another token is another bucket; so is a person's session.
        assert (await client.get(url, headers=bearer(second))).status_code == 200
        assert (await client.get(url, headers=bearer(world.a.token))).status_code == 200
        assert (
            "ratelimit-limit" not in (await client.get(url, headers=bearer(world.a.token))).headers
        )
        now[0] += 20
        assert (await client.get(url, headers=bearer(first))).status_code == 200
        assert_error(await client.get(url, headers=bearer(first)), 429, "rate_limited")
