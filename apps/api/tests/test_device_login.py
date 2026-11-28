"""
The browser sign-in for machines (app/tenancy/device_login.py): a CLI starts a request, a signed-in owner or admin
approves it in the dashboard, and the CLI collects an ordinary API token once. These tests run the whole flow over
HTTP and then try to break each rule: a terminal that polls too fast, a request nobody answers, one answered twice at
the same moment, a role that may not approve, a token that must not be a secret at rest, and a collect that must not
work twice.
"""

import asyncio
import dataclasses
import json
import re
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, bearer, make_platform_app
from pymongo.errors import WriteError
from tenancy_kit import NOW, ManualClock, World, add_member, sha

from app.db import TenancyViolation
from app.ratelimit import RateLimiter
from app.state import Services
from app.tenancy import api_tokens, device_login, scopes, tokens

BASE = "/api/v1/device"
USER_CODE = re.compile(r"^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$")
DEVICE_CODE = re.compile(r"^[A-Za-z0-9_-]{43}$")
READS = sorted(name for name in scopes.SCOPES if name.endswith(":read"))


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def failure(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    """Every failure is `{"error": {"code", "message", ...}}`, never cached; returns the error to look closer."""
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code, error
    assert isinstance(error["message"], str) and error["message"]
    assert set(error) <= {"code", "message", "field", "allowed", "requiredScope"}, error
    assert response.headers.get("cache-control") == "no-store"
    return error


async def start(client: httpx.AsyncClient, **body: Any) -> dict[str, Any]:
    response = await client.post(f"{BASE}/code", json=body)
    assert response.status_code == 200, response.text
    assert response.headers.get("cache-control") == "no-store"
    return response.json()


def poll(client: httpx.AsyncClient, request: dict[str, Any]) -> Any:
    return client.post(f"{BASE}/token", json={"deviceCode": request["deviceCode"]})


def lookup(client: httpx.AsyncClient, request: dict[str, Any], token: str) -> Any:
    return client.get(f"{BASE}/requests/{request['userCode']}", headers=bearer(token))


def approve(client: httpx.AsyncClient, request: dict[str, Any], token: str, org: str) -> Any:
    return client.post(
        f"{BASE}/requests/{request['userCode']}/approve", json={"orgId": org}, headers=bearer(token)
    )


def deny(client: httpx.AsyncClient, request: dict[str, Any], token: str) -> Any:
    return client.post(f"{BASE}/requests/{request['userCode']}/deny", headers=bearer(token))


async def row_of(world: World, request: dict[str, Any]) -> dict[str, Any]:
    row = await world.raw["device_codes"].find_one({"_id": sha(request["deviceCode"])})
    assert row is not None
    return row


async def signed_in(client: httpx.AsyncClient, world: World) -> tuple[dict[str, Any], str]:
    """A request already approved by the alpha owner, and who approved it."""
    request = await start(client, clientName="showbug CLI on test")
    assert (await approve(client, request, world.a.token, world.a.org_id)).status_code == 200
    return request, world.a.token


# --- the flow ---------------------------------------------------------------------------------------------


async def test_a_terminal_starts_a_request_and_is_given_two_codes(
    client: httpx.AsyncClient, services: Services
):
    request = await start(client, clientName="showbug CLI on a laptop")
    assert DEVICE_CODE.fullmatch(request["deviceCode"])
    assert USER_CODE.fullmatch(request["userCode"])
    site = services.settings.dashboard_base_url
    assert request["verificationUri"] == f"{site}/device"
    assert request["verificationUriComplete"] == f"{site}/device?code={request['userCode']}"
    assert request["expiresIn"] == 600 and request["interval"] == 5
    assert request["clientName"] == "showbug CLI on a laptop"
    # Nothing was asked for, so the terminal gets reads and no writes.
    assert request["scopes"] == READS and READS
    assert all(name.endswith(":read") for name in request["scopes"])


async def test_the_whole_flow_from_a_terminal_to_a_working_token(
    client: httpx.AsyncClient, world: World
):
    request = await start(client, clientName="showbug CLI on a laptop")

    waiting = failure(await poll(client, request), 400, "authorization_pending")
    assert "Retry-After" not in waiting  # it is the error object: the header is on the response

    seen = await lookup(client, request, world.a.token)
    assert seen.status_code == 200 and seen.headers["cache-control"] == "no-store"
    page = seen.json()
    assert page["userCode"] == request["userCode"] and page["status"] == "pending"
    assert page["clientName"] == "showbug CLI on a laptop" and page["expiresInDays"] == 30
    assert [s["name"] for s in page["scopes"]] == READS
    assert all(s["description"] for s in page["scopes"])
    assert page["orgs"] == [
        {"id": world.a.org_id, "name": f"Org {world.a.org_id}", "role": "owner"}
    ]

    approved = await approve(client, request, world.a.token, world.a.org_id)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved" and approved.json()["orgId"] == world.a.org_id

    collected = await poll(client, request)
    assert collected.status_code == 200, collected.text
    assert collected.headers["cache-control"] == "no-store"
    got = collected.json()
    secret = got["token"]
    assert tokens.well_formed(tokens.API, secret) and got["tokenType"] == "Bearer"
    assert got["orgId"] == world.a.org_id and got["scopes"] == sorted(READS)
    assert got["name"] == "showbug CLI on a laptop (browser login)"
    assert got["expiresAt"].startswith("2040-02-14T12:00:00")  # the 30-day default

    # It is an ordinary token: it reaches `/me`, as the person who approved, in the organisation they chose.
    me = await client.get("/api/v1/me", headers=bearer(secret))
    assert me.status_code == 200, me.text
    who = me.json()
    assert who["user"]["id"] == world.a.user_id
    assert [org["id"] for org in who["orgs"]] == [world.a.org_id]
    assert who["token"]["name"] == got["name"] and who["token"]["id"] == approved.json()["tokenId"]
    assert set(READS) <= set(who["token"]["scopes"])

    # And only once.
    failure(await poll(client, request), 400, "invalid_device_code")
    again = await lookup(client, request, world.a.token)
    assert again.json()["status"] == "approved"  # a collected request is still an approved one
    failure(await approve(client, request, world.a.token, world.a.org_id), 409, "already_decided")


async def test_a_terminal_can_ask_for_more_than_reads_and_for_a_shorter_life(
    client: httpx.AsyncClient, world: World
):
    request = await start(
        client,
        scopes=["sessions:read", "projects:write", "projects:write"],
        expiresInDays=7,
    )
    assert request["scopes"] == ["projects:write", "sessions:read"]  # sorted, repeats dropped
    assert (await approve(client, request, world.a.token, world.a.org_id)).status_code == 200
    got = (await poll(client, request)).json()
    assert got["scopes"] == ["projects:write", "sessions:read"]
    assert got["expiresAt"].startswith("2040-01-22T12:00:00")
    # What it asked for is what it can do, and no more: a write it did not ask for is refused.
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects",
        json={"name": "From the CLI"},
        headers=bearer(got["token"]),
    )
    assert made.status_code == 201, made.text
    denied = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects/{made.json()['id']}/keys",
        json={},
        headers=bearer(got["token"]),
    )
    error = failure(denied, 403, "insufficient_scope")
    assert error.get("requiredScope", "keys:write") == "keys:write"


async def test_a_read_only_default_token_cannot_write(client: httpx.AsyncClient, world: World):
    request, _ = await signed_in(client, world)
    secret = (await poll(client, request)).json()["token"]
    listed = await client.get(f"/api/v1/orgs/{world.a.org_id}/projects", headers=bearer(secret))
    assert listed.status_code == 200
    refused = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/projects", json={"name": "No"}, headers=bearer(secret)
    )
    failure(refused, 403, "insufficient_scope")


async def test_the_token_is_capped_like_any_other_and_stays_in_its_org(
    client: httpx.AsyncClient, world: World
):
    request, _ = await signed_in(client, world)
    secret = (await poll(client, request)).json()["token"]
    # The owner approved it, but a token never acts as an owner.
    me = (await client.get("/api/v1/me", headers=bearer(secret))).json()
    assert me["orgs"][0]["role"] == "admin"
    elsewhere = await client.get(f"/api/v1/orgs/{world.b.org_id}", headers=bearer(secret))
    failure(elsewhere, 404, "not_found")
    # It cannot approve another sign-in, nor make or revoke tokens: those are for a signed-in person.
    other = await start(client)
    failure(await lookup(client, other, secret), 403, "session_required")
    failure(await approve(client, other, secret, world.a.org_id), 403, "session_required")
    failure(await deny(client, other, secret), 403, "session_required")


async def test_approving_is_audited_as_a_device_login(client: httpx.AsyncClient, world: World):
    request, _ = await signed_in(client, world)
    got = (await poll(client, request)).json()
    event = await world.raw["audit_events"].find_one({"action": "token.created"})
    assert event["org_id"] == world.a.org_id
    assert event["actor"] == {"type": "user", "id": world.a.user_id}
    assert "via" not in event  # a person approved it; no token did anything
    assert (
        event["meta"]["via"] == "device_login" and event["meta"]["client"] == "showbug CLI on test"
    )
    assert event["meta"]["name"] == got["name"] and event["meta"]["scopes"] == sorted(READS)
    assert got["token"] not in json.dumps(event, default=str)
    row = await world.raw["api_tokens"].find_one({"_id": event["target"]["token_id"]})
    assert row["user_id"] == world.a.user_id and row["token_hash"] == sha(got["token"])


# --- nothing secret is kept ------------------------------------------------------------------------------


async def test_only_hashes_of_the_codes_are_stored(client: httpx.AsyncClient, world: World):
    request = await start(client, clientName="tool")
    row = await row_of(world, request)
    assert row["_id"] == sha(request["deviceCode"])
    assert row["user_code_hash"] == sha(request["userCode"].replace("-", ""))
    dump = json.dumps(row, default=str)
    assert request["deviceCode"] not in dump
    assert request["userCode"] not in dump and request["userCode"].replace("-", "") not in dump
    assert row["status"] == "pending" and row["interval"] == 5 and "token_enc" not in row
    assert row["expires_at"] == NOW + timedelta(minutes=10) and row["created_at"] == NOW


async def test_the_token_waits_sealed_and_is_gone_once_collected(
    client: httpx.AsyncClient, world: World
):
    request, _ = await signed_in(client, world)
    waiting = await row_of(world, request)
    assert waiting["status"] == "approved" and waiting["token_enc"].startswith("v1:")
    assert waiting["granted_org"] == world.a.org_id and waiting["user_id"] == world.a.user_id
    secret = (await poll(client, request)).json()["token"]
    # Not in the row while it waited (it was sealed), and not after it was collected.
    assert secret not in json.dumps(waiting, default=str)
    after = await row_of(world, request)
    assert after["status"] == "consumed" and "token_enc" not in after
    dump = json.dumps(after, default=str)
    assert secret not in dump and "sbp_" not in dump
    assert request["deviceCode"] not in dump


async def test_a_sealed_token_cannot_be_moved_to_another_request(
    client: httpx.AsyncClient, services: Services, world: World
):
    first, _ = await signed_in(client, world)
    second = await start(client)
    # Whoever can write the database copies the first request's sealed token into the second, pending one.
    sealed = (await row_of(world, first))["token_enc"]
    await world.raw["device_codes"].update_one(
        {"_id": sha(second["deviceCode"])},
        {"$set": {"status": "approved", "token_enc": sealed, "granted_org": world.a.org_id}},
    )
    broken = await poll(client, second)
    assert (
        broken.status_code == 500
    )  # the seal is bound to its own row: a bug or tampering, never a token


# --- polling ----------------------------------------------------------------------------------------------


async def test_a_terminal_that_polls_too_fast_is_told_to_slow_down(
    client: httpx.AsyncClient, clock: ManualClock, world: World
):
    request = await start(client)
    failure(
        await poll(client, request), 400, "authorization_pending"
    )  # the first poll is never early
    early = await poll(client, request)
    failure(early, 400, "slow_down")
    assert early.headers["retry-after"] == "10"  # the interval grew by five seconds, and it says so
    assert (await row_of(world, request))["interval"] == 10

    clock.advance(seconds=10)
    failure(await poll(client, request), 400, "authorization_pending")  # on time: no complaint
    clock.advance(seconds=2)
    again = await poll(client, request)
    failure(again, 400, "slow_down")
    assert again.headers["retry-after"] == "15"


async def test_a_little_network_jitter_is_not_too_fast(
    client: httpx.AsyncClient, clock: ManualClock
):
    request = await start(client)
    failure(await poll(client, request), 400, "authorization_pending")
    clock.advance(
        seconds=4.2
    )  # asked for every 5: arriving 0.8 s early is the network, not the terminal
    failure(await poll(client, request), 400, "authorization_pending")


async def test_the_interval_stops_growing(client: httpx.AsyncClient, world: World):
    request = await start(client)
    await poll(client, request)
    for _ in range(30):
        await poll(client, request)
    assert (await row_of(world, request))["interval"] == device_login.MAX_INTERVAL


async def test_requests_do_not_affect_each_other(client: httpx.AsyncClient, world: World):
    mine, other = await start(client), await start(client)
    assert mine["userCode"] != other["userCode"] and mine["deviceCode"] != other["deviceCode"]
    assert (await approve(client, other, world.a.token, world.a.org_id)).status_code == 200
    failure(await poll(client, mine), 400, "authorization_pending")
    assert (await poll(client, other)).status_code == 200


# --- a person's answer ------------------------------------------------------------------------------------


async def test_denying_ends_the_request(client: httpx.AsyncClient, world: World):
    request = await start(client)
    denied = await deny(client, request, world.a.token)
    assert denied.status_code == 200 and denied.json()["status"] == "denied"
    failure(await poll(client, request), 400, "access_denied")
    failure(await approve(client, request, world.a.token, world.a.org_id), 409, "already_decided")
    failure(await deny(client, request, world.a.token), 409, "already_decided")
    assert (await lookup(client, request, world.a.token)).json()["status"] == "denied"
    assert await world.raw["api_tokens"].count_documents({}) == 0  # no token was ever made


async def test_a_request_nobody_answers_expires(
    client: httpx.AsyncClient, clock: ManualClock, world: World
):
    request = await start(client)
    clock.advance(minutes=9, seconds=59)
    failure(await poll(client, request), 400, "authorization_pending")
    clock.advance(seconds=2)
    failure(await poll(client, request), 400, "expired_token")
    failure(await lookup(client, request, world.a.token), 410, "expired_token")
    failure(await approve(client, request, world.a.token, world.a.org_id), 410, "expired_token")
    failure(await deny(client, request, world.a.token), 410, "expired_token")
    assert (
        await world.raw["api_tokens"].count_documents({}) == 0
    )  # approving after it ended made nothing


async def test_an_approved_request_that_is_never_collected_cannot_be_collected_late(
    client: httpx.AsyncClient, clock: ManualClock, world: World
):
    request, _ = await signed_in(client, world)
    clock.advance(minutes=11)
    failure(await poll(client, request), 400, "expired_token")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"deviceCode": None},
        {"deviceCode": 7},
        {"deviceCode": ""},
        {"deviceCode": "short"},
        {"deviceCode": "x" * 44},
        {"deviceCode": "x" * 43},  # the right shape, and nobody's
        {"deviceCode": "é" * 43},
        {"deviceCode": ["a"] * 43},
    ],
)
async def test_a_code_that_is_not_one_is_refused_the_same_way(
    client: httpx.AsyncClient, body: dict[str, Any]
):
    failure(await client.post(f"{BASE}/token", json=body), 400, "invalid_device_code")


async def test_a_person_finds_a_request_by_its_short_code_however_it_is_typed(
    client: httpx.AsyncClient, world: World
):
    request = await start(client)
    typed = request["userCode"].lower().replace("-", " ")
    seen = await client.get(f"{BASE}/requests/{typed}", headers=bearer(world.a.token))
    assert seen.status_code == 200 and seen.json()["userCode"] == request["userCode"]
    for wrong in ("BCDF-GHJK", "AAAA-AAAA", "BCDF", "x" * 40, "%00", "BCDF-GHJ%24"):
        failure(
            await client.get(f"{BASE}/requests/{wrong}", headers=bearer(world.a.token)),
            404,
            "not_found",
        )


async def test_the_approval_page_needs_a_signed_in_person(client: httpx.AsyncClient, world: World):
    request = await start(client)
    path = f"{BASE}/requests/{request['userCode']}"
    failure(await client.get(path), 401, "unauthenticated")
    failure(
        await client.post(f"{path}/approve", json={"orgId": world.a.org_id}), 401, "unauthenticated"
    )
    failure(await client.post(f"{path}/deny"), 401, "unauthenticated")
    stranger = f"dbt_{'a' * 43}"
    failure(await client.get(path, headers=bearer(stranger)), 401, "unauthenticated")


# --- who may approve --------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["viewer", "member"])
async def test_only_an_owner_or_admin_may_approve(
    client: httpx.AsyncClient, world: World, role: str
):
    low = await add_member(world.raw, world.a, role)
    request = await start(client)
    page = await lookup(client, request, low.token)
    assert page.status_code == 200 and page.json()["orgs"] == []  # nowhere they may approve
    failure(await approve(client, request, low.token, world.a.org_id), 403, "forbidden")
    assert (await row_of(world, request))["status"] == "pending"  # and nothing changed
    assert await world.raw["api_tokens"].count_documents({}) == 0


async def test_an_admin_may_approve_and_the_token_acts_for_them(
    client: httpx.AsyncClient, world: World
):
    admin = await add_member(world.raw, world.a, "admin")
    request = await start(client)
    page = await lookup(client, request, admin.token)
    assert page.json()["orgs"] == [
        {"id": world.a.org_id, "name": f"Org {world.a.org_id}", "role": "admin"}
    ]
    assert (await approve(client, request, admin.token, world.a.org_id)).status_code == 200
    secret = (await poll(client, request)).json()["token"]
    me = (await client.get("/api/v1/me", headers=bearer(secret))).json()
    assert me["user"]["id"] == admin.user_id and me["orgs"][0]["role"] == "admin"


async def test_a_person_may_approve_only_for_an_organisation_of_theirs(
    client: httpx.AsyncClient, world: World
):
    request = await start(client)
    # Bravo's owner is not a member of alpha: the same 404 as an organisation that does not exist.
    failure(await approve(client, request, world.b.token, world.a.org_id), 404, "not_found")
    failure(await approve(client, request, world.a.token, "org_nope"), 404, "not_found")
    for bad in (None, 5, "", "a/b", "x" * 80):
        response = await client.post(
            f"{BASE}/requests/{request['userCode']}/approve",
            json={"orgId": bad},
            headers=bearer(world.a.token),
        )
        assert failure(response, 422, "invalid_org")["field"] == "orgId"
    assert (await row_of(world, request))["status"] == "pending"
    page = (await lookup(client, request, world.b.token)).json()
    assert [org["id"] for org in page["orgs"]] == [world.b.org_id]  # each sees their own


async def test_an_organisation_that_cannot_make_tokens_is_not_offered(
    client: httpx.AsyncClient, world: World
):
    request = await start(client)
    await world.raw["orgs"].update_one({"_id": world.a.org_id}, {"$set": {"status": "suspended"}})
    assert (await lookup(client, request, world.a.token)).json()["orgs"] == []
    failure(await approve(client, request, world.a.token, world.a.org_id), 403, "org_suspended")
    assert (await row_of(world, request))["status"] == "pending"


async def test_a_full_organisation_refuses_and_the_request_stays_open(
    client: httpx.AsyncClient,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
):
    request = await start(client)
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "taken", "scopes": ["org:read"]},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201
    monkeypatch.setattr(api_tokens, "MAX_ACTIVE_TOKENS", 1)
    failure(await approve(client, request, world.a.token, world.a.org_id), 409, "token_limit")
    assert (await row_of(world, request))[
        "status"
    ] == "pending"  # not approved, no token: retry later
    await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/tokens/{made.json()['id']}", headers=bearer(world.a.token)
    )
    assert (await approve(client, request, world.a.token, world.a.org_id)).status_code == 200


# --- two at once ------------------------------------------------------------------------------------------


async def test_two_approvals_at_the_same_moment_make_one_token(
    client: httpx.AsyncClient, world: World
):
    request = await start(client)
    admin = await add_member(world.raw, world.a, "admin")
    first, second = await asyncio.gather(
        approve(client, request, world.a.token, world.a.org_id),
        approve(client, request, admin.token, world.a.org_id),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    loser = first if first.status_code == 409 else second
    failure(loser, 409, "already_decided")
    assert await world.raw["api_tokens"].count_documents({}) == 1
    assert await world.raw["audit_events"].count_documents({"action": "token.created"}) == 1


async def test_two_polls_at_the_same_moment_collect_the_token_once(
    client: httpx.AsyncClient, world: World
):
    request, _ = await signed_in(client, world)
    answers = await asyncio.gather(*(poll(client, request) for _ in range(4)))
    assert sorted(a.status_code for a in answers) == [200, 400, 400, 400]
    for refused in (a for a in answers if a.status_code == 400):
        failure(refused, 400, "invalid_device_code")


# --- what may be asked -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"scopes": ["projects:read", "nope:read"]}, "invalid_scopes"),
        ({"scopes": []}, "invalid_scopes"),
        ({"scopes": "projects:read"}, "invalid_scopes"),
        ({"scopes": [1]}, "invalid_scopes"),
        ({"expiresInDays": 0}, "invalid_expiry"),
        ({"expiresInDays": 366}, "invalid_expiry"),
        ({"expiresInDays": "7"}, "invalid_expiry"),
        ({"expiresInDays": True}, "invalid_expiry"),
        ({"clientName": 5}, "invalid_client_name"),
        ({"clientName": ["a"]}, "invalid_client_name"),
    ],
)
async def test_a_bad_request_is_refused_and_stores_nothing(
    client: httpx.AsyncClient, world: World, body: dict[str, Any], code: str
):
    failure(await client.post(f"{BASE}/code", json=body), 422, code)
    assert await world.raw["device_codes"].count_documents({}) == 0


async def test_a_body_that_is_not_an_object_is_refused(client: httpx.AsyncClient):
    for content in (b"[1]", b"not json", b'"a"'):
        response = await client.post(
            f"{BASE}/code", content=content, headers={"content-type": "application/json"}
        )
        failure(response, 422, "invalid")


async def test_no_body_at_all_asks_for_the_defaults(client: httpx.AsyncClient):
    response = await client.post(f"{BASE}/code")
    assert response.status_code == 200 and response.json()["clientName"] is None
    assert response.json()["scopes"] == READS


async def test_the_client_name_is_one_short_plain_line(client: httpx.AsyncClient, world: World):
    messy = "  my\ttool\n‮txt​ \x00name  " + "a" * 100
    request = await start(client, clientName=messy)
    name = request["clientName"]
    assert name is not None and len(name) <= 60
    assert name.startswith("my tool txt name aaaa")
    assert name.isprintable() and "‮" not in name and "​" not in name and "  " not in name
    assert (await row_of(world, request))["client_name"] == name
    blank = await start(client, clientName="  \n\t ")
    assert blank["clientName"] is None
    assert "client_name" not in await row_of(world, blank)


async def test_a_name_that_is_all_client_name_still_makes_a_valid_token_name(
    client: httpx.AsyncClient, world: World
):
    request = await start(client, clientName="n" * 100)
    assert (await approve(client, request, world.a.token, world.a.org_id)).status_code == 200
    got = (await poll(client, request)).json()
    assert got["name"] == f"{'n' * 60} (browser login)" and len(got["name"]) <= 80
    unnamed = await start(client)
    assert (await approve(client, unnamed, world.a.token, world.a.org_id)).status_code == 200
    assert (await poll(client, unnamed)).json()["name"] == "Showbug CLI (browser login)"


# --- limits -----------------------------------------------------------------------------------------------


async def test_starting_a_request_is_limited_per_address(services: Services, world: World):
    limited = dataclasses.replace(services, device_start_limiter=RateLimiter(2))
    async with api_client(make_platform_app(limited)) as http:
        await start(http)
        await start(http)
        refused = await http.post(f"{BASE}/code", json={})
        error = failure(refused, 429, "rate_limited")
        assert int(refused.headers["retry-after"]) >= 1 and error["message"]
    assert await world.raw["device_codes"].count_documents({}) == 2  # the third made no row


async def test_polling_and_lookups_are_limited_loosely(services: Services, world: World):
    limited = dataclasses.replace(services, device_poll_limiter=RateLimiter(3))
    async with api_client(make_platform_app(limited)) as http:
        request = await start(http)
        for _ in range(3):  # by address: the terminal
            await poll(http, request)
        failure(await poll(http, request), 429, "rate_limited")
        # By person: the approval page is limited on its own, not by what the terminal did.
        for _ in range(3):
            assert (await lookup(http, request, world.a.token)).status_code == 200
        failure(await lookup(http, request, world.a.token), 429, "rate_limited")
        assert (
            await lookup(http, request, world.b.token)
        ).status_code == 200  # another person's budget


# --- the data layer ---------------------------------------------------------------------------------------


async def test_the_collection_is_reachable_only_by_key_and_hides_its_secrets(
    services: Services, world: World, client: httpx.AsyncClient
):
    request, _ = await signed_in(client, world)
    codes = services.mongo.identity().coll("device_codes")
    key = sha(request["deviceCode"])
    with pytest.raises(TenancyViolation):
        await codes.find_one({"status": "approved"})  # no scanning
    with pytest.raises(TenancyViolation):
        await codes.find_one({"user_code_hash": {"$gt": ""}})  # nor reading a hash a bit at a time
    with pytest.raises(TenancyViolation):
        await codes.find_one({"_id": key}, reveal=["status"])  # only secrets can be revealed
    plain = await codes.find_one({"_id": key})
    assert plain is not None and "token_enc" not in plain and "user_code_hash" not in plain
    revealed = await codes.find_one({"_id": key}, reveal=["token_enc"])
    assert revealed is not None and revealed["token_enc"].startswith("v1:")
    with pytest.raises(TenancyViolation):
        await codes.update_one(
            {"_id": key}, {"$set": {"scopes": ["org:write"]}}
        )  # asked-for scopes are fixed
    with pytest.raises(TenancyViolation):
        await codes.update_one(
            {"_id": key}, {"$set": {"org_id": "org_x"}}
        )  # tenant fields are never written


async def test_the_migration_adds_the_collection_with_its_indexes_and_validator(world: World):
    indexes = await world.raw["device_codes"].index_information()
    assert indexes["user_code_hash_unique"]["unique"] is True
    assert (
        indexes["expires_ttl"]["expireAfterSeconds"] == 3600
    )  # a row outlives its code by an hour
    good = {
        "_id": sha("a"),
        "user_code_hash": sha("b"),
        "status": "pending",
        "scopes": ["org:read"],
        "expires_in_days": 30,
        "interval": 5,
        "created_at": NOW,
        "expires_at": NOW + timedelta(minutes=10),
    }
    for change in (
        {"status": "weird"},
        {"scopes": []},
        {"scopes": ["org"]},
        {"expires_in_days": 0},
        {"interval": 0},
        {"user_code_hash": "short"},
        {"token_enc": "sbp_" + "a" * 43},  # a secret must be sealed, never plain
    ):
        with pytest.raises(WriteError) as refused:
            await world.raw["device_codes"].insert_one({**good, **change})
        assert refused.value.code == 121, change
    await world.raw["device_codes"].insert_one(good)
    with pytest.raises(Exception, match="duplicate key"):
        await world.raw["device_codes"].insert_one(
            {**good, "_id": sha("c")}
        )  # a short code is one request's
