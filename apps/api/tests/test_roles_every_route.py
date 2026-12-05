"""
The OpenAPI document says which role each operation needs (`x-required-role`), and test_api_tokens.py checks
every operation's scope. This checks every operation's role, with people signed in to the dashboard: each lower
role is refused with 403 forbidden, and the documented role gets past the gate, whatever the operation then makes
of the request.

The document and the gate are made from one dependency (`Needs` in app/routes/deps.py), so they cannot disagree;
what can go wrong is a route given the wrong one. The access policy is therefore written out here as well, and a
change to who may do what has to be made in both places.
"""

import dataclasses
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest_asyncio
from app_kit import api_client, bearer, make_platform_app
from tenancy_kit import World, add_member
from test_api_tokens import _fill, _operations

from app.ratelimit import RateLimiter
from app.state import Services
from app.tenancy.dashboard_auth import ROLES

# A viewer reads, may leave, and chooses their own notifications. A member also triages sessions, keeps saved
# views and comments on sessions. Everything else is for admins, and so is reading invites, API tokens, the audit
# log, a provider's options and the plan's usage. No operation is an owner's alone: what only an owner may do (make or remove an
# owner) is checked inside, as is editing only one's own comment. getMe and createOrg need only a signed-in user.
ANYONE_SIGNED_IN = {"getMe", "createOrg"}
VIEWER_WRITES = {"removeMember", "updateNotificationPreferences"}  # leaving, and one's own emails
MEMBER = {
    "updateSession",
    "bulkUpdateSessions",
    "createSavedView",
    "updateSavedView",
    "deleteSavedView",
    "createSessionComment",
    "updateSessionComment",
    "deleteSessionComment",
}
ADMIN_READS = {
    "listApiTokens",
    "listAuditEvents",
    "listConnectionOptions",
    "listInvites",
    "getUsage",
}


def policy(method: str, operation_id: str) -> str | None:
    if operation_id in ANYONE_SIGNED_IN:
        return None
    if operation_id in VIEWER_WRITES:
        return "viewer"
    if operation_id in MEMBER:
        return "member"
    if method == "GET":
        return "admin" if operation_id in ADMIN_READS else "viewer"
    return "admin"


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    roomy = dataclasses.replace(services, token_limiter=RateLimiter(1_000_000))
    async with api_client(make_platform_app(roomy)) as http:
        yield http


async def _send(
    client: httpx.AsyncClient, world: World, method: str, path: str, op: dict[str, Any], who: Any
) -> httpx.Response:
    url = _fill(path, world)
    if op["operationId"] == "removeMember":
        # Anyone may leave: what the gate lets through is removing yourself. Removing someone else needs an
        # admin, which is checked inside.
        url = url.replace("usr_nobody", who.user_id)
    if method == "DELETE" and path.endswith("/origins"):
        url += "?origin=https://x.example"
    sends: dict[str, Any] = {"json": {}} if method in ("POST", "PATCH", "PUT") else {}
    return await client.request(method, url, headers=bearer(who.token), **sends)


async def test_every_operation_enforces_the_role_it_documents(
    client: httpx.AsyncClient, world: World
) -> None:
    people: dict[str, Any] = {"owner": world.a}
    for role in ROLES:
        if role != "owner":
            people[role] = await add_member(world.raw, world.a, role)
    operations = [(m, p, op) for m, p, op in await _operations(client) if op["x-required-role"]]
    assert len(operations) >= 40

    refused = 0
    for method, path, op in operations:
        needed = ROLES.index(op["x-required-role"])
        for role in ROLES[:needed]:
            answer = await _send(client, world, method, path, op, people[role])
            code = answer.json().get("error", {}).get("code") if answer.content else None
            assert (answer.status_code, code) == (403, "forbidden"), (
                op["operationId"],
                role,
                answer.text,
            )
            refused += 1
    assert refused >= 60

    # Let through last, and what deletes the most at the very end: the project, then the org.
    def last(item: tuple[str, str, dict[str, Any]]) -> tuple[bool, int]:
        _method, path, op = item
        return bool(op.get("x-destructive")), -path.count("{")

    for method, path, op in sorted(operations, key=last):
        role = op["x-required-role"]
        answer = await _send(client, world, method, path, op, people[role])
        assert answer.status_code not in (401, 403), (op["operationId"], role, answer.text)


async def test_each_operation_needs_the_role_the_access_policy_gives_it(
    client: httpx.AsyncClient,
) -> None:
    documented = {
        op["operationId"]: op["x-required-role"] for _, _, op in await _operations(client)
    }
    wanted = {
        op["operationId"]: policy(m, op["operationId"]) for m, _, op in await _operations(client)
    }
    assert documented == wanted
    named = ANYONE_SIGNED_IN | VIEWER_WRITES | MEMBER | ADMIN_READS
    assert named <= set(documented)  # nothing named here has gone from the API unnoticed
