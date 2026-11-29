"""
The edges of joining an organisation (app/tenancy/orgs.py) that test_dashboard_api.py does not reach: accepts
that race, an org that is full, someone who became a member another way before accepting, and the caps on orgs
and pending invites. An invite is consumed and its membership made in one transaction, so a refusal leaves the
invite as it was, to be accepted later.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_app
from tenancy_kit import World, invite_doc, membership_doc
from test_dashboard_api import sign_in

from app.routes import dashboard
from app.state import Services
from app.tenancy.orgs import MAX_MEMBERS, MAX_ORGS_PER_USER, MAX_PENDING_INVITES


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_app(services, dashboard.router)) as http:
        yield http


async def _invite(
    client: httpx.AsyncClient, world: World, email: str, role: str = "member"
) -> dict[str, Any]:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/invites",
        json={"email": email, "role": role},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    return made.json()


async def _user_id(world: World, email: str) -> str:
    user = await world.raw["users"].find_one({"email_lc": email})
    assert user is not None
    return str(user["_id"])


async def _roles(world: World, user_id: str) -> list[str]:
    rows = world.raw["memberships"].find({"org_id": world.a.org_id, "user_id": user_id})
    return [row["role"] async for row in rows]


async def test_accepts_that_race_join_once(client: httpx.AsyncClient, world: World) -> None:
    invite = await _invite(client, world, "pat@example.com")
    pat = await sign_in(client, "pat@example.com")
    accept = f"/api/v1/invites/{invite['token']}/accept"
    answers = await asyncio.gather(*(client.post(accept, headers=pat) for _ in range(4)))
    assert sorted(answer.status_code for answer in answers) == [200, 404, 404, 404]
    assert await _roles(world, await _user_id(world, "pat@example.com")) == ["member"]
    assert await world.raw["audit_events"].count_documents({"action": "invite.accepted"}) == 1


async def test_a_full_org_refuses_a_newcomer_and_keeps_the_invite_for_later(
    client: httpx.AsyncClient, world: World
) -> None:
    invite = await _invite(client, world, "pat@example.com")
    have = await world.raw["memberships"].count_documents({"org_id": world.a.org_id})
    await world.raw["memberships"].insert_many(
        [membership_doc(world.a.org_id, f"usr_filler_{n}") for n in range(MAX_MEMBERS - have)]
    )
    pat = await sign_in(client, "pat@example.com")
    accept = f"/api/v1/invites/{invite['token']}/accept"

    assert_error(await client.post(accept, headers=pat), 409, "member_limit")
    row = await world.raw["invites"].find_one({"_id": invite["id"]})
    assert row["status"] == "pending" and "accepted_by" not in row  # the refusal rolled it back
    assert await world.raw["audit_events"].count_documents({"action": "invite.accepted"}) == 0

    await world.raw["memberships"].delete_one({"user_id": "usr_filler_0"})  # someone leaves
    assert (await client.post(accept, headers=pat)).json() == {
        "orgId": world.a.org_id,
        "role": "member",
    }


@pytest.mark.parametrize(("has", "invited"), [("viewer", "admin"), ("owner", "member")])
async def test_accepting_when_already_a_member_keeps_the_role_one_has(
    client: httpx.AsyncClient, world: World, has: str, invited: str
) -> None:
    """An invite never raises a role (an admin invite does not promote a viewer) nor lowers one."""
    invite = await _invite(client, world, "pat@example.com", invited)
    pat = await sign_in(client, "pat@example.com")
    user_id = await _user_id(world, "pat@example.com")
    # Joined another way in the meantime.
    await world.raw["memberships"].insert_one(membership_doc(world.a.org_id, user_id, has))

    answer = await client.post(f"/api/v1/invites/{invite['token']}/accept", headers=pat)
    assert answer.json() == {"orgId": world.a.org_id, "role": has}
    assert await _roles(world, user_id) == [has]


async def test_a_person_in_as_many_orgs_as_allowed_cannot_make_another(
    client: httpx.AsyncClient, world: World
) -> None:
    have = await world.raw["memberships"].count_documents({"user_id": world.a.user_id})
    await world.raw["memberships"].insert_many(
        [
            membership_doc(f"org_more_{n}", world.a.user_id, "owner")
            for n in range(MAX_ORGS_PER_USER - have)
        ]
    )
    made = await client.post(
        "/api/v1/orgs", json={"name": "One too many"}, headers=bearer(world.a.token)
    )
    assert_error(made, 409, "org_limit")


async def test_an_org_with_as_many_pending_invites_as_allowed_cannot_send_another(
    client: httpx.AsyncClient, world: World
) -> None:
    have = await world.raw["invites"].count_documents(
        {"org_id": world.a.org_id, "status": "pending"}
    )
    await world.raw["invites"].insert_many(
        [
            invite_doc(world.a.org_id, f"guest{n}@example.com", f"token-{n}")
            for n in range(MAX_PENDING_INVITES - have)
        ]
    )
    refused = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/invites",
        json={"email": "one-more@example.com", "role": "member"},
        headers=bearer(world.a.token),
    )
    assert_error(refused, 409, "invite_limit")
