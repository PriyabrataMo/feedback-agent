"""
`Idempotency-Key` on creates: a retry (a dropped connection, an agent that did not see the answer) must never make
a second resource. The same key and request replay the first answer; another request under the key is refused;
a failure frees the key; a key is private to its caller and org; and a one-time secret is never kept, so a replay
omits it. Concurrency is tested with the real database, because the claim is a unique insert.
"""

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app
from tenancy_kit import NOW, World, add_member

from app.db import TenancyViolation
from app.state import Services
from app.tenancy import idempotency


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


def keyed(token: str, key: str) -> dict[str, str]:
    return {**bearer(token), "Idempotency-Key": key}


def projects_url(world: World) -> str:
    return f"/api/v1/orgs/{world.a.org_id}/projects"


async def count_projects(world: World, name: str) -> int:
    return await world.raw["projects"].count_documents({"name": name})


async def test_a_retried_create_returns_the_first_answer_and_makes_one_project(
    client: httpx.AsyncClient, world: World
):
    headers = keyed(world.a.token, "site-1")
    first = await client.post(projects_url(world), json={"name": "Site"}, headers=headers)
    again = await client.post(projects_url(world), json={"name": "Site"}, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    assert again.headers["idempotent-replayed"] == "true"
    assert "idempotent-replayed" not in first.headers
    assert await count_projects(world, "Site") == 1
    created = await world.raw["audit_events"].count_documents({"meta.name": "Site"})
    assert created == 1


async def test_the_key_is_only_a_label_for_one_request(client: httpx.AsyncClient, world: World):
    headers = keyed(world.a.token, "k")
    await client.post(projects_url(world), json={"name": "One"}, headers=headers)
    other_body = await client.post(projects_url(world), json={"name": "Two"}, headers=headers)
    assert_error(other_body, 422, "idempotency_key_reused")
    other_path = await client.post(
        f"{projects_url(world)}/{world.a.project_id}/keys", json={"name": "One"}, headers=headers
    )
    assert_error(other_path, 422, "idempotency_key_reused")
    assert await count_projects(world, "Two") == 0


async def test_json_key_order_and_spacing_do_not_make_a_request_different(
    client: httpx.AsyncClient, world: World
):
    headers = {**keyed(world.a.token, "order"), "Content-Type": "application/json"}
    body = {"name": "Ordered", "allowedOrigins": ["https://a.example"]}
    first = await client.post(projects_url(world), content=json.dumps(body), headers=headers)
    reordered = '{ "allowedOrigins": ["https://a.example"],   "name": "Ordered" }'
    again = await client.post(projects_url(world), content=reordered, headers=headers)
    assert again.headers["idempotent-replayed"] == "true" and again.json() == first.json()


async def test_without_a_key_two_creates_make_two_projects(client: httpx.AsyncClient, world: World):
    for _ in range(2):
        made = await client.post(
            projects_url(world), json={"name": "Twin"}, headers=bearer(world.a.token)
        )
        assert made.status_code == 201
    assert await count_projects(world, "Twin") == 2


async def test_a_failure_frees_the_key(client: httpx.AsyncClient, world: World):
    headers = keyed(world.a.token, "retry-me")
    refused = await client.post(projects_url(world), json={}, headers=headers)
    assert_error(refused, 422, "invalid_name")
    assert await world.raw["idempotency_keys"].count_documents({}) == 0
    made = await client.post(projects_url(world), json={"name": "Second try"}, headers=headers)
    assert made.status_code == 201 and "idempotent-replayed" not in made.headers


async def test_a_provider_failure_is_not_remembered_either(client: httpx.AsyncClient, world: World):
    url = f"{projects_url(world)}/{world.a.project_id}/integrations/linear/api-key"
    headers = keyed(world.a.token, "linear-1")
    for _ in range(
        2
    ):  # the fake provider answers 500: the request fails, and fails afresh each time
        failed = await client.post(url, json={"apiKey": "lin_api_x"}, headers=headers)
        assert_error(failed, 422, "provider_unavailable")
    assert await world.raw["idempotency_keys"].count_documents({}) == 0


@pytest.mark.parametrize("key", ["", " ", "a b", "x" * 129, "a/b", "a;b", "a@b", "a\\b", "a*"])
async def test_a_malformed_key_is_refused_and_nothing_is_made(
    client: httpx.AsyncClient, world: World, key: str
):
    response = await client.post(
        projects_url(world), json={"name": "Never"}, headers=keyed(world.a.token, key)
    )
    assert_error(response, 422, "invalid_idempotency_key")
    assert await count_projects(world, "Never") == 0


@pytest.mark.parametrize("key", ["a", "x" * 128, "create-site.v2:retry_1", "UUID-1234"])
async def test_the_allowed_key_alphabet(client: httpx.AsyncClient, world: World, key: str):
    made = await client.post(
        projects_url(world), json={"name": f"K{len(key)}"}, headers=keyed(world.a.token, key)
    )
    assert made.status_code == 201


async def test_a_key_is_private_to_its_caller_and_its_org(client: httpx.AsyncClient, world: World):
    admin = await add_member(world.raw, world.a, "admin")
    body = {"name": "Shared name"}
    mine = await client.post(projects_url(world), json=body, headers=keyed(world.a.token, "same"))
    theirs = await client.post(projects_url(world), json=body, headers=keyed(admin.token, "same"))
    bravo = await client.post(
        f"/api/v1/orgs/{world.b.org_id}/projects", json=body, headers=keyed(world.b.token, "same")
    )
    assert {mine.status_code, theirs.status_code, bravo.status_code} == {201}
    assert len({mine.json()["id"], theirs.json()["id"], bravo.json()["id"]}) == 3
    assert "idempotent-replayed" not in theirs.headers
    assert "idempotent-replayed" not in bravo.headers


async def test_a_token_and_its_creators_session_share_keys(client: httpx.AsyncClient, world: World):
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "ci", "scopes": ["projects:write"]},
        headers=bearer(world.a.token),
    )
    secret = made.json()["token"]
    body = {"name": "Via both"}
    by_session = await client.post(
        projects_url(world), json=body, headers=keyed(world.a.token, "x")
    )
    by_token = await client.post(projects_url(world), json=body, headers=keyed(secret, "x"))
    assert by_token.headers["idempotent-replayed"] == "true"
    assert by_token.json() == by_session.json()


async def test_a_running_request_is_reported_not_run_twice(client: httpx.AsyncClient, world: World):
    body = {"name": "Slow"}
    path = projects_url(world)
    claim = idempotency.claim_id(world.a.org_id, world.a.user_id, "busy")
    await world.raw["idempotency_keys"].insert_one(
        {
            "_id": claim,
            "org_id": world.a.org_id,
            "fingerprint": idempotency.request_fingerprint("POST", path, body),
            "status": "pending",
            "created_at": NOW,
            "expires_at": NOW + idempotency.LEASE,
        }
    )
    response = await client.post(path, json=body, headers=keyed(world.a.token, "busy"))
    assert_error(response, 409, "idempotency_in_progress")
    assert response.headers["retry-after"] == "1"
    assert await count_projects(world, "Slow") == 0


async def test_an_answer_is_kept_a_day_and_the_claim_only_ten_minutes(
    client: httpx.AsyncClient, world: World
):
    await client.post(
        projects_url(world), json={"name": "Kept"}, headers=keyed(world.a.token, "ttl")
    )
    [row] = await world.raw["idempotency_keys"].find({}).to_list(None)
    assert row["status"] == "complete" and row["expires_at"] == NOW + idempotency.TTL
    assert idempotency.TTL.total_seconds() == 24 * 3600
    assert idempotency.LEASE.total_seconds() == 600
    indexes = await world.raw["idempotency_keys"].index_information()
    assert indexes["expires_ttl"]["expireAfterSeconds"] == 0  # the database reaps expired records


async def test_a_one_time_secret_is_never_kept_so_a_replay_omits_it(
    client: httpx.AsyncClient, world: World
):
    invite_url = f"/api/v1/orgs/{world.a.org_id}/invites"
    body = {"email": "new@dana.example", "role": "member"}
    first = await client.post(invite_url, json=body, headers=keyed(world.a.token, "inv"))
    again = await client.post(invite_url, json=body, headers=keyed(world.a.token, "inv"))
    assert first.status_code == 201 and again.status_code == 201
    assert first.json()["token"].startswith("ivt_") and first.json()["url"]
    replayed = again.json()
    assert "token" not in replayed and "url" not in replayed
    assert replayed["id"] == first.json()["id"] and replayed["email"] == first.json()["email"]
    hook_url = f"{projects_url(world)}/{world.a.project_id}/integrations/webhook"
    hook = {"url": "https://127.0.0.1:9/in"}
    made = await client.post(hook_url, json=hook, headers=keyed(world.a.token, "hook"))
    replay = await client.post(hook_url, json=hook, headers=keyed(world.a.token, "hook"))
    assert made.json()["secret"].startswith("whsec_") and "secret" not in replay.json()
    assert replay.json()["destination"]["id"] == made.json()["destination"]["id"]
    stored = json.dumps([r async for r in world.raw["idempotency_keys"].find({})], default=str)
    assert "whsec_" not in stored and "ivt_" not in stored
    assert await world.raw["destinations"].count_documents({"kind": "webhook"}) == 1


async def test_keys_and_invites_and_webhooks_are_all_replayable(
    client: httpx.AsyncClient, world: World
):
    key_url = f"{projects_url(world)}/{world.a.project_id}/keys"
    first = await client.post(key_url, json={"label": "Prod"}, headers=keyed(world.a.token, "pk"))
    again = await client.post(key_url, json={"label": "Prod"}, headers=keyed(world.a.token, "pk"))
    assert first.status_code == 201 and again.json() == first.json()
    stored = await world.raw["project_keys"].count_documents({"label": "Prod"})
    assert stored == 1


async def test_simultaneous_requests_with_one_key_make_exactly_one_project(
    client: httpx.AsyncClient, world: World
):
    headers = keyed(world.a.token, "race")
    answers = await asyncio.gather(
        *(
            client.post(projects_url(world), json={"name": "Race"}, headers=headers)
            for _ in range(8)
        )
    )
    assert await count_projects(world, "Race") == 1
    outcomes = {a.status_code for a in answers}
    assert outcomes <= {201, 409}, [a.text for a in answers]
    assert 201 in outcomes
    created = {a.json()["id"] for a in answers if a.status_code == 201}
    assert len(created) == 1  # every success is the same project
    for loser in (a for a in answers if a.status_code == 409):
        assert_error(loser, 409, "idempotency_in_progress")


async def test_a_get_ignores_the_header(client: httpx.AsyncClient, world: World):
    response = await client.get(projects_url(world), headers=keyed(world.a.token, "ignored"))
    assert response.status_code == 200 and "idempotent-replayed" not in response.headers
    assert await world.raw["idempotency_keys"].count_documents({}) == 0


async def test_rows_belong_to_their_org_only(client: httpx.AsyncClient, world: World):
    await client.post(projects_url(world), json={"name": "Mine"}, headers=keyed(world.a.token, "k"))
    [row] = await world.raw["idempotency_keys"].find({}).to_list(None)
    assert row["org_id"] == world.a.org_id
    assert (
        await world.mongo.org(world.b.org).coll("idempotency_keys").find_one({"_id": row["_id"]})
    ) is None
    with pytest.raises(TenancyViolation):  # the fingerprint is immutable
        await (
            world.mongo.org(world.a.org)
            .coll("idempotency_keys")
            .update_one({"_id": row["_id"]}, {"$set": {"fingerprint": "0" * 64}})
        )


async def test_one_person_may_reuse_a_key_in_two_orgs(client: httpx.AsyncClient, world: World):
    """`_id` is unique across the collection, so the org is in it: a script's fixed key must work in every org."""
    await world.raw["memberships"].insert_one(
        {
            "_id": "mem_both",
            "org_id": world.b.org_id,
            "user_id": world.a.user_id,
            "role": "owner",
            "created_at": NOW,
        }
    )
    headers = keyed(world.a.token, "create-the-site")
    body = {"name": "Same everywhere"}
    first = await client.post(projects_url(world), json=body, headers=headers)
    second = await client.post(
        f"/api/v1/orgs/{world.b.org_id}/projects", json=body, headers=headers
    )
    assert first.status_code == second.status_code == 201, second.text
    assert first.json()["id"] != second.json()["id"]
    assert "idempotent-replayed" not in second.headers
    rows = await world.raw["idempotency_keys"].find({}).to_list(None)
    assert sorted(r["org_id"] for r in rows) == sorted([world.a.org_id, world.b.org_id])
    replay = await client.post(projects_url(world), json=body, headers=headers)
    assert replay.headers["idempotent-replayed"] == "true" and replay.json() == first.json()
