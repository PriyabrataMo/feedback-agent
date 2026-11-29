"""
Half a UTF-16 surrogate pair in a JSON body. JSON may escape one ("\\ud83d"), Python parses it into a str, and no
UTF-8 can encode it, so MongoDB refuses the whole write: a 500, and on `/end` a session that never ends. Every
JSON body goes through one of two parsers (app/http.py for the widget, app/routes/deps.py for the management API,
which MCP tool calls reach through the app); each must hand on text MongoDB can store.

Bodies are sent as JSON text with the escapes in it (`json.dumps` writes them so), as a client would.
"""

import dataclasses
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import ScriptedRealtime, api_client, bearer, make_platform_app, sdk_headers
from tenancy_kit import World, add_member
from test_isolation_every_route import THINGS, Things, _body, _operations, _query

from app.main import create_app
from app.ratelimit import RateLimiter
from app.state import Services
from app.tenancy import scopes
from app.tenancy.sdk_keys import SdkKeys

HALF = "\ud83d"  # the first half of 😀, alone
REPLACED = "�"

# Keys whose values are free text: with half a pair added they still pass validation, so they reach the database.
FREE_TEXT = {"name", "label", "title", "q", "text", "message", "description", "note", "body"}


def _with_half(value: Any, everywhere: bool, key: str = "") -> Any:
    if isinstance(value, dict):
        return {k: _with_half(v, everywhere, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_with_half(v, everywhere, key) for v in value]
    if isinstance(value, str) and (everywhere or key in FREE_TEXT):
        return value + HALF
    return value


def _json(value: Any) -> dict[str, Any]:
    """As a client sends it: the escapes in the text (`json.dumps` writes them so)."""
    return {"content": json.dumps(value), "headers": {"content-type": "application/json"}}


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    roomy = dataclasses.replace(services, token_limiter=RateLimiter(1_000_000))
    app = make_platform_app(roomy)
    app.state.ticket_http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(500))
    )
    async with api_client(app) as http:
        yield http


async def test_no_operation_answers_500_to_half_a_surrogate_pair(
    client: httpx.AsyncClient, world: World
) -> None:
    member = await add_member(world.raw, world.a, "member")
    mine = dataclasses.replace(
        Things.nobody(),
        project_id=world.a.project_id,
        session_id=world.a.session_ids[1],
        user_id=member.user_id,
        origin=world.a.origin,
    )
    values = {name: getattr(mine, name) for name in THINGS}
    owner = bearer(world.a.token)
    stored: dict[str, int] = {}
    with_body = [(m, p, op) for m, p, op in await _operations(client) if "requestBody" in op]
    assert len(with_body) >= 19
    for method, path, op in with_body:
        url = path.format(org_id=world.a.org_id, provider="linear", **values)
        body = _body(op["operationId"], mine)
        assert body is not None, op["operationId"]
        for everywhere in (False, True):
            request = _json(_with_half(body, everywhere))
            answer = await client.request(
                method,
                url,
                params=_query(op["operationId"], mine),
                content=request["content"],
                headers={**owner, **request["headers"]},
            )
            assert answer.status_code < 500, (op["operationId"], everywhere, answer.text)
            if not everywhere:
                stored[op["operationId"]] = answer.status_code
    assert len(stored) == len(with_body)
    # The free text reached the database, mended, where an operation stores it.
    for operation in (
        "createProject",
        "updateProject",
        "createProjectKey",
        "createApiToken",
        "createSessionComment",
    ):
        assert stored[operation] in (200, 201), (operation, stored[operation])
    project = await world.raw["projects"].find_one({"_id": world.a.project_id})
    assert project["name"].endswith(REPLACED)
    comment = await world.raw["comments"].find_one({"body": {"$regex": "^Planted by alpha"}})
    assert comment is not None and comment["body"].endswith(REPLACED)


async def test_an_mcp_call_with_half_a_surrogate_pair_is_answered_not_a_500(
    client: httpx.AsyncClient, world: World
) -> None:
    made = await client.post(
        f"/api/v1/orgs/{world.a.org_id}/tokens",
        json={"name": "agent", "scopes": list(scopes.SCOPES)},
        headers=bearer(world.a.token),
    )
    assert made.status_code == 201, made.text
    token = bearer(made.json()["token"])
    call = {
        "jsonrpc": "2.0",
        "id": "call" + HALF,
        "method": "tools/call",
        "params": {
            "name": "create_project",
            "arguments": {"name": "Agent" + HALF, "allowedOrigins": ["https://agent.example"]},
        },
    }
    request = _json(call)
    answer = await client.post(
        "/mcp", content=request["content"], headers={**token, **request["headers"]}
    )
    assert answer.status_code < 500, answer.text
    reply = answer.json()
    assert reply["id"] == "call" + REPLACED
    names = [row["name"] async for row in world.raw["projects"].find({"org_id": world.a.org_id})]
    assert "Agent" + REPLACED in names


# --- the widget ------------------------------------------------------------------------------------


@pytest.mark.blocking_data_plane
async def test_half_a_surrogate_pair_from_the_widget_never_stops_a_session(
    services: Services, world: World, realtime: ScriptedRealtime
) -> None:
    app = create_app(services.settings, realtime=realtime)
    app.state.services = services
    app.state.sdk_keys = SdkKeys(services.mongo)
    widget = sdk_headers(world.a.public_key, origin=world.a.origin)
    async with api_client(app) as sdk:
        start = _json(
            {
                "url": f"{world.a.origin}/cart{HALF}",
                "endUser": {"id": "u" + HALF, "name": "Ann" + HALF},
            }
        )
        started = await sdk.post(
            "/api/v1/sessions", content=start["content"], headers={**widget, **start["headers"]}
        )
        assert started.status_code == 201, started.text
        session_id = started.json()["sessionId"]
        end = _json(
            {
                "transcript": [{"role": "user", "text": f"pay {HALF} fails", "at": 1}],
                "usage": {"in" + HALF: 3},
                "context": {
                    "consoleLogs": [{"level": "error" + HALF, "message": "boom" + HALF, "at": 1}],
                    "clicks": [{"selector": "button#pay" + HALF, "text": "Pay" + HALF, "at": 1}],
                    "networkRequests": [
                        {"type": "fetch", "url": f"{world.a.origin}/api{HALF}", "status": 500}
                    ],
                    "navigations": [{"url": f"{world.a.origin}/x{HALF}", "from": "", "at": 1}],
                },
            }
        )
        ended = await sdk.post(
            f"/api/v1/sessions/{session_id}/end",
            content=end["content"],
            headers={**widget, **end["headers"]},
        )
        assert ended.status_code == 200, ended.text
    row = await world.raw["sessions"].find_one({"_id": session_id})
    assert row["status"] == "ended"
    assert row["transcript"][0]["text"] == f"pay {REPLACED} fails"
    assert row["usage"] == {"in" + REPLACED: 3}
    assert row["context"]["consoleLogs"][0]["message"] == "boom" + REPLACED
