"""
Org A can never reach org B, through any operation of the management API.

The operations come from the OpenAPI document, so a route added later is attacked too without anyone having to
remember to. Org B is given one of everything an org can own (members, an invite, keys, an API token, sessions,
a saved view, a Linear connection, a webhook and a Linear integration, a delivery, a comment). Then org A's
owner, signed in and through an API token holding every scope, asks for B's things two ways, for every
operation:

- under B's org id, with B's ids: the answer is exactly what an org that does not exist gets, and never a success;
- under A's own org id, with B's ids in the path, the query or the body: the answer is exactly what an id that
  does not exist gets.

Every request is valid apart from whose ids it names (a real body, every required parameter), so it reaches the
lookup instead of failing validation first. Afterwards B's rows are exactly as they were, no answer carried any of
B's data, and nothing was sent to any provider.
"""

import dataclasses
import json
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest_asyncio
from app_kit import api_client, bearer, make_platform_app
from tenancy_kit import World, add_member

from app.integrations.destinations import seal, storable
from app.ratelimit import RateLimiter
from app.state import Services
from app.tenancy import scopes
from app.tenancy.ids import new_id
from app.tenancy.recordings import MongoSessions
from app.tenancy.scope import OrgScope, ProjectScope

# The path parameters that name one thing an org owns (`org_id` and `provider` are handled apart).
THINGS = (
    "project_id",
    "user_id",
    "invite_id",
    "key_id",
    "token_id",
    "destination_id",
    "connection_id",
    "delivery_id",
    "session_id",
    "view_id",
    "comment_id",
)
PREFIX = {
    "project_id": "prj",
    "user_id": "usr",
    "invite_id": "inv",
    "key_id": "key",
    "token_id": "tok",
    "destination_id": "dst",
    "connection_id": "con",
    "delivery_id": "dlv",
    "session_id": "ses",
    "view_id": "viw",
    "comment_id": "cmt",
}
NOBODY_ORG = "org_00000000deadbeef"

# Strings only org B's rows hold. Org A never sends any of them, so none may come back to it.
B_SECRETS = {
    "bravo-linear-secret",
    "bravo-webhook-secret",
    "hooks.bravo.example",
    "Bravo triage view",
    "Bravo CI token",
    "Bravo Linear workspace",
    "The bravo checkout hangs",
    "new@bravo.example",
    "admin@bravo.example",
    "Bravo comment on checkout",
}


@dataclasses.dataclass(frozen=True)
class Things:
    project_id: str
    user_id: str
    invite_id: str
    key_id: str
    token_id: str
    destination_id: str
    connection_id: str
    delivery_id: str
    session_id: str
    view_id: str
    comment_id: str
    origin: str

    @classmethod
    def nobody(cls) -> "Things":
        """Well-formed ids that no org holds: what B's must be indistinguishable from."""
        made = {name: f"{PREFIX[name]}_00000000deadbeef" for name in THINGS}
        return cls(**made, origin="https://nobody.example")


@dataclasses.dataclass(frozen=True)
class Bravo:
    things: Things
    linear_destination_id: str
    markers: frozenset[str]  # B_SECRETS plus B's public keys and B's API token


# --- org B, with one of everything -----------------------------------------------------------------


async def _seed_bravo(services: Services, client: httpx.AsyncClient, world: World) -> Bravo:
    b = world.b
    now = services.clock.now()
    owner = bearer(b.token)
    admin = await add_member(world.raw, b, "admin")
    await world.raw["users"].update_one(
        {"_id": admin.user_id},
        {"$set": {"email": "admin@bravo.example", "email_lc": "admin@bravo.example"}},
    )

    connection: dict[str, Any] = {
        "_id": new_id("con"),
        "org_id": b.org_id,
        "kind": "linear",
        "auth": "api_key",
        "status": "active",
        "account": {"id": "acct-bravo", "name": "Bravo Linear workspace"},
        "config": {},
        "health": {},
        "created_at": now,
        "updated_at": now,
    }
    connection["secret_enc"] = seal(services.secrets, connection, "token", "bravo-linear-secret")
    stored = {k: v for k, v in connection.items() if k != "org_id"}
    await services.mongo.org(OrgScope(b.org_id)).coll("connections").insert_one(stored)

    scope = ProjectScope(b.org_id, b.project_id)
    destinations = services.mongo.project(scope).coll("destinations")
    webhook: dict[str, Any] = {
        "_id": new_id("dst"),
        "org_id": b.org_id,
        "project_id": b.project_id,
        "kind": "webhook",
        "status": "active",
        "auth": "secret",
        "account": {"name": "hooks.bravo.example"},
        "config": {"url": "https://hooks.bravo.example/in", "events": ["session.completed"]},
        "health": {"failures": 0},
        "created_at": now,
        "updated_at": now,
    }
    webhook["secret_enc"] = seal(services.secrets, webhook, "webhook", "bravo-webhook-secret")
    linear = {
        **{k: v for k, v in webhook.items() if k != "secret_enc"},
        "_id": new_id("dst"),
        "kind": "linear",
        "auth": "api_key",
        "account": {"name": "Bravo Linear workspace"},
        "connection_id": connection["_id"],
        "config": {"team_id": "team-bravo", "team_name": "Bravo team", "label_ids": []},
    }
    for row in (webhook, linear):
        await destinations.insert_one(storable(row))

    # A session that ended with something to report, so B also has a transcript and queued deliveries.
    store = MongoSessions(services.mongo, scope, now, 600)
    session_id = new_id("ses")
    await store.create(
        id=session_id,
        url="https://app.bravo.example/checkout",
        user_agent="",
        end_user=None,
        realtime_provider="mock",
    )
    said = [{"role": "user", "text": "The bravo checkout hangs", "at": 1}]
    assert await store.end(session_id, transcript=said, context=None, usage=None)
    delivery = await world.raw["deliveries"].find_one(
        {"session_id": session_id, "destination_id": webhook["_id"]}
    )
    assert delivery is not None

    view = await client.post(
        f"/api/v1/orgs/{b.org_id}/views",
        json={"name": "Bravo triage view", "filter": {"triage": "open"}, "shared": True},
        headers=owner,
    )
    assert view.status_code == 201, view.text
    comment = await client.post(
        f"/api/v1/orgs/{b.org_id}/sessions/{session_id}/comments",
        json={"body": "Bravo comment on checkout"},
        headers=owner,
    )
    assert comment.status_code == 201, comment.text
    token = await client.post(
        f"/api/v1/orgs/{b.org_id}/tokens",
        json={"name": "Bravo CI token", "scopes": list(scopes.SCOPES)},
        headers=owner,
    )
    assert token.status_code == 201, token.text
    invite = await world.raw["invites"].find_one({"org_id": b.org_id})
    key = await world.raw["project_keys"].find_one({"project_id": b.project_id})
    return Bravo(
        things=Things(
            project_id=b.project_id,
            user_id=admin.user_id,
            invite_id=invite["_id"],
            key_id=key["_id"],
            token_id=token.json()["id"],
            destination_id=webhook["_id"],
            connection_id=connection["_id"],
            delivery_id=delivery["_id"],
            session_id=session_id,
            view_id=view.json()["id"],
            comment_id=comment.json()["id"],
            origin=b.origin,
        ),
        linear_destination_id=linear["_id"],
        markers=frozenset(B_SECRETS | {b.public_key, b.public_key2, token.json()["token"]}),
    )


async def _bravo_rows(world: World) -> dict[str, list[dict[str, Any]]]:
    """Every row of every collection that belongs to org B, or to its people."""
    b = world.b
    people = {row["user_id"] async for row in world.raw["memberships"].find({"org_id": b.org_id})}
    out: dict[str, list[dict[str, Any]]] = {}
    for name in sorted(await world.raw.list_collection_names()):
        if name == "schema_migrations":
            continue
        rows = await world.raw[name].find({}).to_list(None)
        mine = [
            row
            for row in rows
            if row.get("org_id") == b.org_id
            or row.get("_id") == b.org_id
            or (name == "users" and row["_id"] in people)
            or (name == "auth_tokens" and row.get("user_id") in people)
        ]
        out[name] = sorted(mine, key=lambda row: str(row["_id"]))
    return out


# --- what a valid request to each operation looks like -----------------------------------------------


def _body(operation_id: str, things: Things) -> dict[str, Any] | None:
    """A body the operation would accept, naming `things`. Every operation with a body must be here."""
    bodies: dict[str, dict[str, Any]] = {
        "createOrg": {"name": "Alpha two"},
        "renameOrg": {"name": "Renamed by alpha"},
        "changeMemberRole": {"role": "viewer"},
        "createInvite": {"email": "spy@alpha.example", "role": "member"},
        "createProject": {"name": "Planted by alpha", "allowedOrigins": ["https://evil.example"]},
        "updateProject": {"name": "Renamed by alpha", "allowedOrigins": ["https://evil.example"]},
        "addAllowedOrigin": {"origin": "https://evil.example"},
        "createProjectKey": {"label": "planted"},
        "createApiToken": {"name": "planted", "scopes": ["org:read"]},
        "bulkUpdateSessions": {"ids": [things.session_id], "triage": "ignored"},
        "updateSession": {"triage": "ignored"},
        "createIntegration": {
            "kind": "linear",
            "connectionId": things.connection_id,
            "teamId": "team-1",
            "teamName": "Team",
        },
        "createWebhook": {"url": "https://evil.example/hook", "events": ["session.completed"]},
        "updateIntegration": {"status": "paused"},
        "connectLinearApiKey": {"apiKey": "lin_api_" + "x" * 40},
        "connectGithubToken": {"token": "ghp_" + "x" * 36},
        "startConnectionOAuth": {"projectId": things.project_id},
        "createSavedView": {"name": "Planted", "filter": {"project": things.project_id}},
        "updateSavedView": {"name": "Renamed by alpha", "shared": False},
        "createSlackIntegration": {"url": "https://hooks.slack.com/services/T000/B000/XXXX"},
        "createSessionComment": {"body": "Planted by alpha", "mentions": [things.user_id]},
        "updateSessionComment": {"body": "Edited by alpha", "mentions": [things.user_id]},
        "updateNotificationPreferences": {"newReport": False},
    }
    return bodies.get(operation_id)


def _query(operation_id: str, things: Things) -> dict[str, str]:
    """Required query parameters, and the filters that take an id."""
    return {
        "removeAllowedOrigin": {"origin": things.origin},
        "listDeliveries": {"destination": things.destination_id, "session": things.session_id},
        "listSessions": {"project": things.project_id},
    }.get(operation_id, {})


def _url(path: str, org_id: str, things: Things, project_id: str | None = None) -> str:
    values = {name: getattr(things, name) for name in THINGS}
    if project_id is not None:
        values["project_id"] = project_id
    return path.format(org_id=org_id, provider="linear", **values)


def _named(path: str) -> set[str]:
    return set(re.findall(r"{(\w+)}", path)) & set(THINGS)


@dataclasses.dataclass
class Attack:
    """One request and its twin: the same request with every one of B's ids swapped for an id nobody holds."""

    label: str
    method: str
    url: str
    twin_url: str
    body: dict[str, Any] | None
    twin_body: dict[str, Any] | None
    query: dict[str, str]
    twin_query: dict[str, str]


def _attacks(
    operation_id: str, method: str, path: str, world: World, bravo: Things
) -> list[Attack]:
    """What to send to one operation: nothing for the two that name no org (`getMe`, `createOrg`)."""
    if "{org_id}" not in path:
        return []
    nobody = Things.nobody()
    a = world.a
    body, twin_body = _body(operation_id, bravo), _body(operation_id, nobody)
    query, twin_query = _query(operation_id, bravo), _query(operation_id, nobody)

    def attack(label: str, org_id: str, twin_org_id: str, project_id: str | None = None) -> Attack:
        return Attack(
            f"{operation_id} {label}",
            method,
            _url(path, org_id, bravo, project_id),
            _url(path, twin_org_id, nobody, project_id),
            body,
            twin_body,
            query,
            twin_query,
        )

    # B's org with B's ids; the twin is an org that does not exist.
    out = [attack("in B's org", world.b.org_id, NOBODY_ORG)]
    named = _named(path)
    in_request = body != twin_body or query != twin_query
    if named or in_request:
        # A's own org, with B's ids (and B's project, if the path has one).
        out.append(attack("in A's org naming B's things", a.org_id, a.org_id))
    if "project_id" in named and (named - {"project_id"} or in_request):
        # A's own project, with B's other ids.
        out.append(attack("in A's project naming B's things", a.org_id, a.org_id, a.project_id))
    return out


def _body_of(response: httpx.Response, swap: dict[str, str]) -> Any:
    """A success's body with B's ids swapped for nobody's, and without the id of anything it just made."""
    text = response.text
    for old, new in swap.items():
        text = text.replace(old, new)
    parsed = json.loads(text) if text else None
    if response.status_code == 201 and isinstance(parsed, dict):
        parsed.pop("id", None)
    return parsed


def _answer(response: httpx.Response) -> tuple[int, str | None]:
    """The part of an answer a caller can branch on: the status and, for a failure, the error code."""
    try:
        parsed = response.json()
    except ValueError:
        parsed = None
    error = parsed.get("error") if isinstance(parsed, dict) else None
    code = error.get("code") if isinstance(error, dict) else error
    return response.status_code, code if isinstance(code, str) else None


# --- the fixtures ----------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def outbound() -> list[httpx.Request]:
    return []


@pytest_asyncio.fixture
async def client(
    services: Services, outbound: list[httpx.Request]
) -> AsyncIterator[httpx.AsyncClient]:
    # Hundreds of requests from one API token: lift its per-minute limit, which has tests of its own.
    roomy = dataclasses.replace(services, token_limiter=RateLimiter(1_000_000))
    app = make_platform_app(roomy)

    def provider(request: httpx.Request) -> httpx.Response:
        outbound.append(request)
        return httpx.Response(500)

    app.state.ticket_http = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    async with api_client(app) as http:
        yield http


async def _operations(client: httpx.AsyncClient) -> list[tuple[str, str, dict[str, Any]]]:
    doc = (await client.get("/api/v1/openapi.json")).json()
    return [
        (method.upper(), path, op)
        for path, item in doc["paths"].items()
        for method, op in item.items()
    ]


async def _send(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None,
    query: dict[str, str],
) -> httpx.Response:
    extra: dict[str, Any] = {"params": query} if query else {}
    if method in ("POST", "PATCH", "PUT"):
        extra["json"] = body if body is not None else {}
    return await client.request(method, url, headers=headers, **extra)


# --- the sweep -------------------------------------------------------------------------------------


async def test_no_operation_lets_one_org_reach_another(
    services: Services, client: httpx.AsyncClient, world: World, outbound: list[httpx.Request]
):
    bravo = await _seed_bravo(services, client, world)
    operations = await _operations(client)
    with_body = {op["operationId"] for _, _, op in operations if "requestBody" in op}
    missing = sorted(op_id for op_id in with_body if _body(op_id, bravo.things) is None)
    assert not missing, f"add a valid body for {missing} to _body()"

    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "alpha agent", "scopes": list(scopes.SCOPES)},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    credentials = {
        "A's owner": bearer(world.a.token),
        "A's API token": bearer(made.json()["token"]),
    }
    before = await _bravo_rows(world)

    nobody = Things.nobody()
    swap = {getattr(bravo.things, name): getattr(nobody, name) for name in THINGS}
    problems: list[str] = []
    attacked: set[str] = set()
    for method, path, op in operations:
        for attack in _attacks(op["operationId"], method, path, world, bravo.things):
            attacked.add(op["operationId"])
            for who, headers in credentials.items():
                where = f"{who}: {attack.label} ({method} {attack.url})"
                got = await _send(client, method, attack.url, headers, attack.body, attack.query)
                twin = await _send(
                    client, method, attack.twin_url, headers, attack.twin_body, attack.twin_query
                )
                if _answer(got) != _answer(twin):
                    problems.append(f"{where}: {_answer(got)} but nobody's ids get {_answer(twin)}")
                if "B's org" in attack.label and got.status_code < 400:
                    problems.append(f"{where}: succeeded with {got.status_code}")
                if who == "A's owner" and "B's org" in attack.label:
                    if _answer(got) != (404, "not_found"):
                        problems.append(f"{where}: {_answer(got)}, not 404 not_found")
                leaked = sorted(m for m in bravo.markers if m in got.text)
                if leaked:
                    problems.append(f"{where}: the answer carries {leaked}")
                if got.status_code < 300 and _body_of(got, swap) != _body_of(twin, {}):
                    problems.append(f"{where}: {got.text} but nobody's ids get {twin.text}")

    assert not problems, "\n".join(problems)
    org_operations = {op["operationId"] for _, path, op in operations if "{org_id}" in path}
    assert attacked == org_operations, sorted(org_operations - attacked)
    assert len(attacked) >= 50
    assert await _bravo_rows(world) == before
    assert not outbound, [str(request.url) for request in outbound]


async def test_the_invite_link_route_is_closed_to_another_org(
    services: Services, client: httpx.AsyncClient, world: World
):
    """`.../invites/{id}/link` is outside the OpenAPI document (a signed-in admin's), so it is checked here."""
    bravo = await _seed_bravo(services, client, world)
    before = await _bravo_rows(world)
    auth = bearer(world.a.token)
    for org_id in (world.b.org_id, world.a.org_id):
        url = f"/api/v1/orgs/{org_id}/invites/{bravo.things.invite_id}/link"
        twin = f"/api/v1/orgs/{org_id}/invites/{Things.nobody().invite_id}/link"
        got, nobody = await client.post(url, headers=auth), await client.post(twin, headers=auth)
        assert _answer(got) == _answer(nobody) == (404, "not_found"), got.text
        assert not any(marker in got.text for marker in bravo.markers)
    assert await _bravo_rows(world) == before


async def test_no_mcp_tool_reaches_another_org(
    services: Services, client: httpx.AsyncClient, world: World
):
    """An agent's tools act in its token's org, whatever ids or org it names."""
    bravo = await _seed_bravo(services, client, world)
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "alpha agent", "scopes": list(scopes.SCOPES)},
        headers=bearer(world.a.token),
    )
    secret = made.json()["token"]
    listed = await client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=bearer(secret)
    )
    tools = listed.json()["result"]["tools"]
    assert len(tools) >= 40
    before = await _bravo_rows(world)
    arguments: dict[str, Any] = {
        **{name: getattr(bravo.things, name) for name in THINGS},
        "origin": bravo.things.origin,
        "provider": "linear",
        "destination": bravo.things.destination_id,
        "session": bravo.things.session_id,
        "project": bravo.things.project_id,
    }
    problems = []
    for tool in tools:
        properties = tool.get("inputSchema", {}).get("properties", {})
        offered = {**arguments, **(_body(_operation_of(tool), bravo.things) or {})}
        given = {k: v for k, v in offered.items() if k in properties}
        message = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool["name"], "arguments": given},
        }
        answer = await client.post("/mcp", json=message, headers=bearer(secret))
        text = json.dumps(answer.json())
        leaked = sorted(m for m in bravo.markers if m in text)
        if leaked:
            problems.append(f"{tool['name']}: the answer carries {leaked}")
    assert not problems, "\n".join(problems)
    assert await _bravo_rows(world) == before


def _operation_of(tool: dict[str, Any]) -> str:
    """`list_projects` -> `listProjects`."""
    head, *rest = tool["name"].split("_")
    return head + "".join(part.title() for part in rest)
