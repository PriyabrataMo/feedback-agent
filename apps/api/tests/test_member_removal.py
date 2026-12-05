"""
Removing someone from an organisation takes what was theirs there with them: the sessions they were assigned are
unassigned (an assignee is a member or nobody, app/sessions.py) and their notification switches go. What is theirs
in another organisation stays.
"""

from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from app_kit import api_client, bearer, make_platform_app
from tenancy_kit import World, add_member, membership_doc

from app.state import Services


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


async def _assign(client: httpx.AsyncClient, org_id: str, sid: str, user_id: str, token: str):
    url = f"/api/v1/orgs/{org_id}/sessions/{sid}"
    res = await client.patch(url, json={"assigneeId": user_id}, headers=bearer(token))
    assert res.status_code == 200, res.text


async def _switch_on(client: httpx.AsyncClient, org_id: str, token: str):
    url = f"/api/v1/orgs/{org_id}/notifications/preferences"
    res = await client.put(url, json={"newReport": True}, headers=bearer(token))
    assert res.status_code == 200, res.text


async def test_removing_a_member_unassigns_their_sessions_and_drops_their_switches(
    client: httpx.AsyncClient, world: World
):
    member = await add_member(world.raw, world.a, "member")
    await world.raw["memberships"].insert_one(
        membership_doc(world.b.org_id, member.user_id, "member")
    )
    theirs, owners, elsewhere = (
        world.a.session_ids[1],
        world.a.session_ids[2],
        world.b.session_ids[1],
    )
    await _assign(client, world.a.org_id, theirs, member.user_id, world.a.token)
    await _assign(client, world.a.org_id, owners, world.a.user_id, world.a.token)
    await _assign(client, world.b.org_id, elsewhere, member.user_id, world.b.token)
    for org_id in (world.a.org_id, world.b.org_id):
        await _switch_on(client, org_id, member.token)
    await _switch_on(client, world.a.org_id, world.a.token)

    removed = await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/members/{member.user_id}", headers=bearer(world.a.token)
    )
    assert removed.status_code == 204

    rows = {r["_id"]: r async for r in world.raw["sessions"].find({})}
    assert rows[theirs].get("assignee_id") is None
    assert rows[owners]["assignee_id"] == world.a.user_id
    assert rows[elsewhere]["assignee_id"] == member.user_id  # another organisation's: untouched
    prefs = {(r["org_id"], r["user_id"]) async for r in world.raw["notification_prefs"].find({})}
    assert prefs == {(world.a.org_id, world.a.user_id), (world.b.org_id, member.user_id)}
    event = await world.raw["audit_events"].find_one({"action": "member.removed"})
    assert event["meta"] == {"sessions_unassigned": 1}
