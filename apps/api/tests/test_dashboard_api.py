"""
The control plane over HTTP: sign-in, organisations, members, invites, projects and keys.

Each rule that protects a tenant has a test that tries to break it from the other tenant, from a role
that is too low, and with a credential that is stale. `world` seeds two orgs (alpha, bravo); alpha's
owner is the usual caller and bravo is who must never be reachable.
"""

import asyncio
import dataclasses
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_app
from tenancy_kit import ManualClock, World, add_member

from app.routes import dashboard
from app.state import Services
from app.tenancy import tokens
from app.tenancy.errors import Unauthenticated
from app.tenancy.google import GoogleIdentity


class FakeGoogle:
    """Stands in for Google: a token is good if the test registered it, with the nonce it was issued for."""

    def __init__(self) -> None:
        self.tokens: dict[str, tuple[str, GoogleIdentity]] = {}

    def issue(self, sub: str, email: str, *, nonce: str = "n-1", name: str | None = None) -> str:
        token = f"google-token-{len(self.tokens)}"
        self.tokens[token] = (nonce, GoogleIdentity(sub, email, name, None))
        return token

    async def verify(self, id_token: str, *, nonce: str) -> GoogleIdentity:
        found = self.tokens.get(id_token)
        if found is None or found[0] != nonce:
            raise Unauthenticated("invalid_google_token")
        return found[1]


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest_asyncio.fixture
async def client(services: Services, google: FakeGoogle) -> AsyncIterator[httpx.AsyncClient]:
    app = make_app(dataclasses.replace(services, google=google), dashboard.router)
    async with api_client(app) as http:
        yield http


async def sign_in(client: httpx.AsyncClient, email: str, name: str | None = None) -> dict[str, str]:
    response = await client.post("/api/v1/auth/dev", json={"email": email, "name": name})
    assert response.status_code == 200, response.text
    return bearer(response.json()["token"])


# --- sign-in ----------------------------------------------------------------------------------------


async def test_google_sign_in_creates_an_account_once(
    client: httpx.AsyncClient, google: FakeGoogle, world: World
):
    first = await client.post(
        "/api/v1/auth/google",
        json={"id_token": google.issue("g-100", "Dana@Example.com", name="Dana"), "nonce": "n-1"},
    )
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    user = first.json()["user"]
    assert user["email"] == "Dana@Example.com" and user["name"] == "Dana"
    # The same Google account under a new address is still the same user.
    again = await client.post(
        "/api/v1/auth/google",
        json={"id_token": google.issue("g-100", "dana.new@example.com"), "nonce": "n-1"},
    )
    assert again.json()["user"]["id"] == user["id"]
    assert await world.raw["users"].count_documents({"google_sub": "g-100"}) == 1
    me = await client.get("/api/v1/me", headers=bearer(first.json()["token"]))
    assert me.json() | {"apiUrl": "", "loaderUrl": "", "dashboardUrl": "", "docsUrl": ""} == {
        "user": {**user, "pictureUrl": None},
        "orgs": [],
        "apiUrl": "",
        "loaderUrl": "",
        "dashboardUrl": "",
        "docsUrl": "",
    }


async def test_the_token_is_stored_only_as_a_hash(
    client: httpx.AsyncClient, google: FakeGoogle, world: World
):
    response = await client.post(
        "/api/v1/auth/google", json={"id_token": google.issue("g-1", "a@b.co"), "nonce": "n-1"}
    )
    token = response.json()["token"]
    assert await world.raw["auth_tokens"].find_one({"_id": token}) is None
    assert await world.raw["auth_tokens"].find_one({"_id": tokens.hash_token(token)}) is not None


async def test_google_sign_in_links_an_existing_account_by_address(
    client: httpx.AsyncClient, google: FakeGoogle, world: World
):
    response = await client.post(
        "/api/v1/auth/google",
        json={"id_token": google.issue("g-owner", world.a.email.upper()), "nonce": "n-1"},
    )
    assert response.json()["user"]["id"] == world.a.user_id
    orgs = (await client.get("/api/v1/me", headers=bearer(response.json()["token"]))).json()["orgs"]
    assert [org["id"] for org in orgs] == [world.a.org_id]
    # A different Google account claiming the same address does not get the account.
    other = await client.post(
        "/api/v1/auth/google",
        json={"id_token": google.issue("g-thief", world.a.email), "nonce": "n-1"},
    )
    assert_error(other, 403, "account_conflict")


@pytest.mark.parametrize(
    "body",
    [
        {"id_token": "unknown", "nonce": "n-1"},
        {"id_token": "google-token-0", "nonce": "another-login"},
    ],
)
async def test_a_bad_google_token_is_refused(
    client: httpx.AsyncClient, google: FakeGoogle, body: dict[str, str]
):
    google.issue("g-1", "a@b.co")
    assert_error(await client.post("/api/v1/auth/google", json=body), 401, "invalid_google_token")


async def test_google_sign_in_without_a_client_id_says_so(services: Services):
    async with api_client(make_app(services, dashboard.router)) as http:
        response = await http.post("/api/v1/auth/google", json={"id_token": "x", "nonce": "n"})
    assert_error(response, 503, "google_not_configured")


async def test_dev_sign_in_does_not_exist_in_production(services: Services):
    settings = dataclasses.replace(services.settings, environment="production")
    app = make_app(dataclasses.replace(services, settings=settings), dashboard.router)
    async with api_client(app) as http:
        assert_error(
            await http.post("/api/v1/auth/dev", json={"email": "a@b.co"}), 404, "not_found"
        )


async def test_demo_sign_in_is_off_by_default(client: httpx.AsyncClient):
    body = {"email": "demo@example.com", "password": "x"}
    assert_error(await client.post("/api/v1/auth/demo", json=body), 404, "not_found")
    assert (await client.get("/api/v1/auth/methods")).json()["demo"] is False


async def test_demo_sign_in_takes_one_account_and_limits_attempts(
    services: Services, monkeypatch: pytest.MonkeyPatch
):
    from app.tenancy import accounts, passwords

    monkeypatch.setattr(accounts, "_demo_failures", [])
    settings = dataclasses.replace(
        services.settings,
        environment="preprod",
        demo_login_email="Demo@Example.com",
        demo_login_password_hash=passwords._hash_sync("correct horse battery"),
    )
    app = make_app(dataclasses.replace(services, settings=settings), dashboard.router)
    async with api_client(app) as http:
        url = "/api/v1/auth/demo"
        assert (await http.get("/api/v1/auth/methods")).json() == {
            "google": False,
            "demo": True,
            "dev": False,
        }
        good = {"email": "demo@example.com", "password": "correct horse battery"}
        wrong = ({**good, "password": "nope"}, {**good, "email": "x@example.com"}, {})
        lone_surrogate = await http.post(url, content=b'{"email": "\\ud800"}')
        assert_error(lone_surrogate, 401, "invalid_credentials")
        for bad in wrong:
            assert_error(await http.post(url, json=bad), 401, "invalid_credentials")
        for _ in range(2):  # a success is not counted
            response = await http.post(url, json=good)
            assert response.status_code == 200, response.text
        me = await http.get("/api/v1/me", headers=bearer(response.json()["token"]))
        assert me.json()["user"]["email"] == "Demo@Example.com"
        assert_error(await http.post(url, json=wrong[0]), 401, "invalid_credentials")
        assert_error(await http.post(url, json=good), 429, "rate_limited")


@pytest.mark.parametrize("header", [None, "Bearer nope", "Basic abc", "Bearer "])
async def test_requests_without_a_good_token_are_unauthenticated(
    client: httpx.AsyncClient, header: str | None
):
    headers = {} if header is None else {"Authorization": header}
    assert_error(await client.get("/api/v1/me", headers=headers), 401, "unauthenticated")


async def test_a_token_dies_on_sign_out_and_on_expiry(
    client: httpx.AsyncClient, clock: ManualClock
):
    auth = await sign_in(client, "dana@example.com")
    assert (await client.post("/api/v1/auth/logout", headers=auth)).status_code == 204
    assert_error(await client.get("/api/v1/me", headers=auth), 401, "unauthenticated")
    auth = await sign_in(client, "dana@example.com")
    clock.advance(days=7, seconds=1)
    assert_error(await client.get("/api/v1/me", headers=auth), 401, "unauthenticated")


async def test_a_disabled_user_is_locked_out(client: httpx.AsyncClient, world: World):
    await world.raw["users"].update_one({"_id": world.a.user_id}, {"$set": {"status": "disabled"}})
    assert_error(
        await client.get("/api/v1/me", headers=bearer(world.a.token)), 401, "unauthenticated"
    )


# --- organisations ----------------------------------------------------------------------------------


async def test_creating_an_org_makes_the_caller_its_owner(client: httpx.AsyncClient, world: World):
    auth = await sign_in(client, "dana@example.com")
    created = await client.post("/api/v1/orgs", json={"name": "  Acme   Inc "}, headers=auth)
    assert created.status_code == 201
    org = created.json()
    assert org["name"] == "Acme Inc" and org["slug"] == "acme-inc" and org["role"] == "owner"
    me = (await client.get("/api/v1/me", headers=auth)).json()
    assert [(o["id"], o["role"]) for o in me["orgs"]] == [(org["id"], "owner")]
    events = await world.raw["audit_events"].find({"org_id": org["id"]}).to_list()
    assert [event["action"] for event in events] == ["org.created"]
    # A second org of the same name gets a slug of its own.
    twin = (await client.post("/api/v1/orgs", json={"name": "Acme Inc"}, headers=auth)).json()
    assert twin["slug"].startswith("acme-inc-") and twin["id"] != org["id"]


@pytest.mark.parametrize("name", [None, "", "   ", 7, "x" * 121])
async def test_an_org_needs_a_name(client: httpx.AsyncClient, name: Any):
    auth = await sign_in(client, "dana@example.com")
    assert_error(
        await client.post("/api/v1/orgs", json={"name": name}, headers=auth), 422, "invalid_name"
    )


async def test_another_orgs_urls_do_not_exist(client: httpx.AsyncClient, world: World):
    auth = bearer(world.a.token)
    for path in (
        "",
        "/members",
        "/projects",
        "/invites",
        "/audit",
        f"/projects/{world.b.project_id}",
    ):
        assert_error(
            await client.get(f"/api/v1/orgs/{world.b.org_id}{path}", headers=auth), 404, "not_found"
        )
    assert_error(await client.get("/api/v1/orgs/org_missing", headers=auth), 404, "not_found")
    # A project id from another org, asked for under my own org, is just as absent.
    assert_error(
        await client.get(
            f"/api/v1/orgs/{world.a.org_id}/projects/{world.b.project_id}", headers=auth
        ),
        404,
        "not_found",
    )


async def test_a_suspended_org_is_closed_to_its_members(client: httpx.AsyncClient, world: World):
    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"status": "suspended"}})
    response = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/projects", headers=bearer(world.a.token)
    )
    assert_error(response, 403, "org_suspended")


async def test_roles_gate_what_a_member_may_change(client: httpx.AsyncClient, world: World):
    org = f"/api/v1/orgs/{world.a.org_id}"
    viewer = await add_member(world.raw, world.a, "viewer")
    member = await add_member(world.raw, world.a, "member")
    for who in (viewer, member):
        auth = bearer(who.token)
        assert (await client.get(f"{org}/projects", headers=auth)).status_code == 200
        assert (await client.get(f"{org}/members", headers=auth)).status_code == 200
        assert_error(
            await client.post(f"{org}/projects", json={"name": "X"}, headers=auth), 403, "forbidden"
        )
        assert_error(await client.patch(org, json={"name": "X"}, headers=auth), 403, "forbidden")
        assert_error(await client.get(f"{org}/invites", headers=auth), 403, "forbidden")
        assert_error(
            await client.post(
                f"{org}/invites", json={"email": "x@y.co", "role": "viewer"}, headers=auth
            ),
            403,
            "forbidden",
        )
    renamed = await client.patch(org, json={"name": "Alpha Two"}, headers=bearer(world.a.token))
    assert renamed.json()["name"] == "Alpha Two"


# --- members ----------------------------------------------------------------------------------------


async def test_members_are_listed_with_who_they_are(client: httpx.AsyncClient, world: World):
    admin = await add_member(world.raw, world.a, "admin")
    response = await client.get(
        f"/api/v1/orgs/{world.a.org_id}/members", headers=bearer(world.a.token)
    )
    members = {m["userId"]: m for m in response.json()["members"]}
    assert members[world.a.user_id]["role"] == "owner"
    assert members[admin.user_id]["email"] == admin.email
    assert "password_hash" not in response.text


async def test_only_an_owner_touches_ownership_and_the_last_owner_stays(
    client: httpx.AsyncClient, world: World
):
    org = f"/api/v1/orgs/{world.a.org_id}/members"
    admin = await add_member(world.raw, world.a, "admin")
    member = await add_member(world.raw, world.a, "member")
    as_admin, as_owner = bearer(admin.token), bearer(world.a.token)
    promoted = await client.patch(
        f"{org}/{member.user_id}", json={"role": "admin"}, headers=as_admin
    )
    assert promoted.json() == {"userId": member.user_id, "role": "admin"}
    assert_error(
        await client.patch(f"{org}/{member.user_id}", json={"role": "owner"}, headers=as_admin),
        403,
        "owner_required",
    )
    assert_error(
        await client.delete(f"{org}/{world.a.user_id}", headers=as_admin), 403, "owner_required"
    )
    assert_error(
        await client.patch(f"{org}/{world.a.user_id}", json={"role": "admin"}, headers=as_owner),
        409,
        "last_owner",
    )
    assert_error(
        await client.delete(f"{org}/{world.a.user_id}", headers=as_owner), 409, "last_owner"
    )
    assert_error(
        await client.patch(f"{org}/{member.user_id}", json={"role": "boss"}, headers=as_owner),
        422,
        "invalid_role",
    )
    # With a second owner, the first may step down.
    await client.patch(f"{org}/{admin.user_id}", json={"role": "owner"}, headers=as_owner)
    assert (await client.delete(f"{org}/{world.a.user_id}", headers=as_owner)).status_code == 204
    assert_error(await client.get(org, headers=as_owner), 404, "not_found")


async def test_two_owners_leaving_at_once_leave_one_behind(client: httpx.AsyncClient, world: World):
    org = f"/api/v1/orgs/{world.a.org_id}/members"
    other = await add_member(world.raw, world.a, "owner", "second-owner")
    left = await asyncio.gather(
        client.delete(f"{org}/{world.a.user_id}", headers=bearer(world.a.token)),
        client.delete(f"{org}/{other.user_id}", headers=bearer(other.token)),
    )
    assert sorted(r.status_code for r in left) == [204, 409]


async def test_anyone_may_leave_but_not_remove_others(client: httpx.AsyncClient, world: World):
    org = f"/api/v1/orgs/{world.a.org_id}/members"
    viewer = await add_member(world.raw, world.a, "viewer")
    member = await add_member(world.raw, world.a, "member")
    assert_error(
        await client.delete(f"{org}/{member.user_id}", headers=bearer(viewer.token)),
        403,
        "forbidden",
    )
    assert (
        await client.delete(f"{org}/{viewer.user_id}", headers=bearer(viewer.token))
    ).status_code == 204
    assert_error(
        await client.delete(f"{org}/{world.b.user_id}", headers=bearer(world.a.token)),
        404,
        "not_found",
    )


# --- invites ----------------------------------------------------------------------------------------


async def test_an_invite_is_accepted_only_by_its_address(client: httpx.AsyncClient, world: World):
    org = f"/api/v1/orgs/{world.a.org_id}"
    created = await client.post(
        f"{org}/invites",
        json={"email": "Pat@Example.com", "role": "admin"},
        headers=bearer(world.a.token),
    )
    assert created.status_code == 201
    invite = created.json()
    assert invite["url"] == f"http://localhost:3000/invite/{invite['token']}"
    stored = await world.raw["invites"].find_one({"_id": invite["id"]})
    assert stored["token_hash"] == tokens.hash_token(invite["token"]) and invite[
        "token"
    ] not in str(stored)
    listed = (await client.get(f"{org}/invites", headers=bearer(world.a.token))).json()["invites"]
    assert invite["id"] in [i["id"] for i in listed] and "token" not in str(listed)

    preview = await client.get(f"/api/v1/invites/{invite['token']}")
    assert preview.json()["orgId"] == world.a.org_id and preview.json()["role"] == "admin"

    stranger = await sign_in(client, "mallory@example.com")
    accept = f"/api/v1/invites/{invite['token']}/accept"
    assert_error(await client.post(accept, headers=stranger), 403, "invite_email_mismatch")
    assert_error(await client.post(accept), 401, "unauthenticated")
    pat = await sign_in(client, "pat@example.com")
    assert (await client.post(accept, headers=pat)).json() == {
        "orgId": world.a.org_id,
        "role": "admin",
    }
    assert (await client.get(f"{org}/invites", headers=pat)).status_code == 200
    # Used once.
    assert_error(await client.post(accept, headers=pat), 404, "not_found")
    assert_error(await client.get(f"/api/v1/invites/{invite['token']}"), 404, "not_found")


async def test_invites_expire_can_be_revoked_and_are_replaced(
    client: httpx.AsyncClient, world: World, clock: ManualClock
):
    org = f"/api/v1/orgs/{world.a.org_id}/invites"
    owner = bearer(world.a.token)
    body = {"email": "pat@example.com", "role": "member"}
    first = (await client.post(org, json=body, headers=owner)).json()
    clock.advance(seconds=61)  # one email per address a minute (app/mail/jobs.py, test_mail.py)
    second = (await client.post(org, json=body, headers=owner)).json()
    assert_error(await client.get(f"/api/v1/invites/{first['token']}"), 404, "not_found")
    assert (await client.get(f"/api/v1/invites/{second['token']}")).status_code == 200
    assert (await client.delete(f"{org}/{second['id']}", headers=owner)).status_code == 204
    assert_error(await client.delete(f"{org}/{second['id']}", headers=owner), 404, "not_found")
    assert_error(await client.get(f"/api/v1/invites/{second['token']}"), 404, "not_found")
    clock.advance(seconds=61)
    third = (await client.post(org, json=body, headers=owner)).json()
    clock.advance(days=7, seconds=1)
    assert_error(await client.get(f"/api/v1/invites/{third['token']}"), 404, "not_found")
    assert_error(await client.get("/api/v1/invites/not-a-token"), 404, "not_found")


async def test_invite_rules(client: httpx.AsyncClient, world: World):
    org = f"/api/v1/orgs/{world.a.org_id}/invites"
    admin = await add_member(world.raw, world.a, "admin")
    assert_error(
        await client.post(
            org, json={"email": "x@y.co", "role": "owner"}, headers=bearer(admin.token)
        ),
        403,
        "owner_required",
    )
    owner = bearer(world.a.token)
    assert_error(
        await client.post(org, json={"email": "nope", "role": "member"}, headers=owner),
        422,
        "invalid_email",
    )
    assert_error(
        await client.post(org, json={"email": admin.email, "role": "member"}, headers=owner),
        409,
        "already_member",
    )
    # Another org's invite cannot be revoked from here.
    theirs = await world.raw["invites"].find_one({"org_id": world.b.org_id})
    assert_error(await client.delete(f"{org}/{theirs['_id']}", headers=owner), 404, "not_found")


# --- projects and keys ------------------------------------------------------------------------------


async def test_a_project_comes_with_a_key_and_normalised_origins(
    client: httpx.AsyncClient, world: World
):
    org = f"/api/v1/orgs/{world.a.org_id}/projects"
    owner = bearer(world.a.token)
    created = await client.post(
        org,
        json={"name": "Web App", "allowedOrigins": ["https://App.Example.com:443/"]},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["slug"] == "web-app" and project["allowedOrigins"] == ["https://app.example.com"]
    assert project["limits"]["max_session_seconds"] == 180
    [key] = project["keys"]
    assert tokens.public_key_well_formed(key["publicKey"]) and key["status"] == "active"
    stored = await world.raw["project_keys"].find_one({"public_key": key["publicKey"]})
    assert (stored["org_id"], stored["project_id"]) == (world.a.org_id, project["id"])
    listed = (await client.get(org, headers=owner)).json()["projects"]
    assert project["id"] in [p["id"] for p in listed]
    assert world.b.project_id not in [p["id"] for p in listed]
    assert_error(
        await client.post(
            org, json={"name": "X", "allowedOrigins": ["not an origin"]}, headers=owner
        ),
        422,
        "invalid_origins",
    )


async def test_a_project_is_updated_field_by_field(client: httpx.AsyncClient, world: World):
    url = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}"
    owner = bearer(world.a.token)
    updated = await client.patch(
        url,
        json={
            "name": "Renamed",
            "allowedOrigins": ["http://localhost:5173"],
            "limits": {"max_sessions_per_hour": 5},
            "reviewRequired": True,
        },
        headers=owner,
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["name"] == "Renamed" and body["allowedOrigins"] == ["http://localhost:5173"]
    assert (
        body["limits"]["max_sessions_per_hour"] == 5
        and body["limits"]["max_session_seconds"] == 180
    )
    assert body["reviewRequired"] is True
    assert_error(
        await client.patch(url, json={"limits": {"max_session_seconds": 99999}}, headers=owner),
        422,
        "invalid_limits",
    )
    assert_error(
        await client.patch(url, json={"org_id": world.b.org_id}, headers=owner), 422, "invalid"
    )
    assert_error(await client.patch(url, json={}, headers=owner), 422, "invalid")
    assert_error(
        await client.patch(url, json={"status": "deleting"}, headers=owner), 422, "invalid_status"
    )
    theirs = f"/api/v1/orgs/{world.a.org_id}/projects/{world.b.project_id}"
    assert_error(
        await client.patch(theirs, json={"name": "Mine now"}, headers=owner), 404, "not_found"
    )


async def test_keys_are_created_and_revoked(client: httpx.AsyncClient, world: World):
    url = f"/api/v1/orgs/{world.a.org_id}/projects/{world.a.project_id}/keys"
    owner = bearer(world.a.token)
    created = await client.post(url, json={"label": "Staging"}, headers=owner)
    assert created.status_code == 201
    key = created.json()
    assert key["label"] == "Staging"
    keys = (await client.get(url, headers=owner)).json()["keys"]
    assert {world.a.public_key, key["publicKey"]} <= {k["publicKey"] for k in keys}
    revoked = await client.delete(f"{url}/{key['id']}", headers=owner)
    assert revoked.json()["status"] == "revoked" and revoked.json()["revokedAt"] is not None
    assert (await client.delete(f"{url}/{key['id']}", headers=owner)).json()["status"] == "revoked"
    # A key of the org's other project, or of another org, is not this project's to revoke.
    other = await world.raw["project_keys"].find_one({"project_id": world.a.project2_id})
    theirs = await world.raw["project_keys"].find_one({"org_id": world.b.org_id})
    for row in (other, theirs):
        assert_error(await client.delete(f"{url}/{row['_id']}", headers=owner), 404, "not_found")
    assert (await world.raw["project_keys"].find_one({"_id": theirs["_id"]}))["status"] == "active"


async def test_every_change_is_audited(client: httpx.AsyncClient, world: World):
    org = f"/api/v1/orgs/{world.a.org_id}"
    owner = bearer(world.a.token)
    await world.raw["audit_events"].delete_many({})
    project = (await client.post(f"{org}/projects", json={"name": "Docs"}, headers=owner)).json()
    await client.post(f"{org}/projects/{project['id']}/keys", json={}, headers=owner)
    await client.post(f"{org}/invites", json={"email": "p@q.co", "role": "viewer"}, headers=owner)
    events = (await client.get(f"{org}/audit", headers=owner)).json()["events"]
    assert sorted(e["action"] for e in events) == [
        "invite.created",
        "key.created",
        "project.created",
    ]
    assert {e["actor"]["id"] for e in events} == {world.a.user_id}
    assert {e["projectId"] for e in events if e["action"] != "invite.created"} == {project["id"]}


async def test_a_large_body_is_refused(client: httpx.AsyncClient, world: World):
    response = await client.post(
        "/api/v1/orgs", content=b'{"name":"' + b"x" * 20_000 + b'"}', headers=bearer(world.a.token)
    )
    assert_error(response, 413, "too_large")
