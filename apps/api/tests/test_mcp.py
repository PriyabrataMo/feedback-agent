"""
`POST /mcp`: the same account management, offered to an AI agent as MCP tools. The tool list is derived from the
OpenAPI document, so these tests check the derivation (what is and is not a tool, how destructive ones are
marked, that an agent never has to know an org id) and that a tool call is a real API call: the token's
scopes, its creator's role, the rate limit, idempotency and the audit log's `via` all apply unchanged.
"""

import dataclasses
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, bearer, make_platform_app
from fastapi import FastAPI
from tenancy_kit import World

from app.ratelimit import RateLimiter
from app.routes import mcp as mcp_module
from app.state import Services
from app.tenancy import scopes, tokens


@pytest_asyncio.fixture
async def app(services: Services) -> FastAPI:
    return make_platform_app(services)


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(app) as http:
        yield http


async def make_token(
    client: httpx.AsyncClient, world: World, *names: str, org: str | None = None
) -> tuple[str, str]:
    response = await client.post(
        f"/api/v1/orgs/{org or world.a.org_id}/tokens",
        json={"name": "agent", "scopes": list(names)},
        headers=bearer(world.a.token),
    )
    assert response.status_code == 201, response.text
    return response.json()["token"], response.json()["id"]


async def rpc(
    client: httpx.AsyncClient, token: str, method: str, params: Any = None, ident: Any = 1
) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        message["params"] = params
    response = await client.post("/mcp", json=message, headers=bearer(token))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    return response.json()


async def call(
    client: httpx.AsyncClient, token: str, name: str, arguments: dict[str, Any] | None = None
) -> tuple[bool, str]:
    answer = await rpc(client, token, "tools/call", {"name": name, "arguments": arguments or {}})
    result = answer["result"]
    return result["isError"], result["content"][0]["text"]


ALL = tuple(scopes.SCOPES)
OPEN_WORLD = {
    "test_integration",
    "test_connection",
    "list_connection_options",
    "connect_linear_api_key",
    "connect_github_token",
    "disconnect_connection",
    "retry_delivery",
    "retry_session_tickets",
    "verify_install",
    "search_docs",  # the docs tools read the docs site (app/docs_tools.py)
    "get_doc",
}
# Offered to every token whatever its scopes: they answer from the docs, not from the organisation.
DOCS = {"search_docs", "get_doc"}


# --- the protocol -----------------------------------------------------------------------------------


async def test_initialize_negotiates_a_version_and_describes_the_server(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, *ALL)
    asked = await rpc(client, secret, "initialize", {"protocolVersion": "2025-06-18"})
    result = asked["result"]
    assert asked["jsonrpc"] == "2.0" and asked["id"] == 1
    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "showbug"
    assert world.a.org_id in result["instructions"] and "DESTRUCTIVE" in result["instructions"]
    unknown = await rpc(client, secret, "initialize", {"protocolVersion": "1999-01-01"})
    assert unknown["result"]["protocolVersion"] == mcp_module.PROTOCOLS[0]
    bare = await rpc(client, secret, "initialize")
    assert bare["result"]["protocolVersion"] == mcp_module.PROTOCOLS[0]
    assert (await rpc(client, secret, "ping"))["result"] == {}


async def test_notifications_get_no_answer_and_a_batch_is_answered_in_one(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, "org:read")
    note = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=bearer(secret),
    )
    assert note.status_code == 202 and note.content == b""
    reply = (
        await client.post(  # a client's answer to a server request (there are none) is ignored too
            "/mcp", json={"jsonrpc": "2.0", "id": 9, "result": {}}, headers=bearer(secret)
        )
    )
    assert reply.status_code == 202
    batch = await client.post(
        "/mcp",
        json=[
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": "two", "method": "ping"},
        ],
        headers=bearer(secret),
    )
    assert [a["id"] for a in batch.json()] == [1, "two"]
    only_notes = await client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "method": "notifications/initialized"}],
        headers=bearer(secret),
    )
    assert only_notes.status_code == 202


async def test_protocol_errors_are_json_rpc_errors(client: httpx.AsyncClient, world: World):
    secret, _ = await make_token(client, world, "org:read")
    unknown = await rpc(client, secret, "resources/list")
    assert unknown["error"]["code"] == -32601 and "resources/list" in unknown["error"]["message"]
    no_tool = await rpc(client, secret, "tools/call", {"name": "format_the_disk"})
    assert no_tool["error"]["code"] == -32602
    bad_params = await rpc(client, secret, "tools/call", [1, 2])
    assert bad_params["error"]["code"] == -32602
    bad_args = await rpc(client, secret, "tools/call", {"name": "get_org", "arguments": "x"})
    assert bad_args["error"]["code"] == -32602
    junk = await client.post("/mcp", json="a string", headers=bearer(secret))
    assert junk.json()["error"]["code"] == -32600
    broken = await client.post(
        "/mcp", content=b"{not json", headers={**bearer(secret), "Content-Type": "application/json"}
    )
    assert broken.status_code == 400 and broken.json()["error"]["code"] == -32700
    huge = await client.post("/mcp", content=b"x" * 70_000, headers=bearer(secret))
    assert huge.status_code == 413


async def test_there_is_no_stream_to_open_and_no_session_to_end(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, "org:read")
    for method in ("GET", "DELETE"):
        response = await client.request(method, "/mcp", headers=bearer(secret))
        assert response.status_code == 405 and response.headers["allow"] == "POST"
        assert response.json()["error"]["code"] == "method_not_allowed"


# --- who may use it ----------------------------------------------------------------------------------


async def test_only_an_api_token_is_an_mcp_credential(client: httpx.AsyncClient, world: World):
    secret, made_id = await make_token(client, world, "org:read")
    await client.delete(
        f"/api/v1/orgs/{world.a.org_id}/tokens/{made_id}", headers=bearer(world.a.token)
    )
    unknown = tokens.new_token(tokens.API)
    for credential in (world.a.token, secret, unknown, "nope"):  # a session, revoked, unknown, junk
        response = await client.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=bearer(credential)
        )
        assert response.status_code == 401, credential
        assert response.headers["www-authenticate"] == 'Bearer realm="showbug"'
        assert response.json()["error"]["code"] == "unauthenticated"
    none = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert none.status_code == 401 and "www-authenticate" in none.headers


# --- the tools ---------------------------------------------------------------------------------------


async def test_the_tools_are_the_operations_an_agent_can_use(
    app: FastAPI, client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, *ALL)
    tools = (await rpc(client, secret, "tools/list"))["result"]["tools"]
    names = {t["name"] for t in tools}
    assert len(tools) == len(names) >= 30
    assert {
        "get_me",
        "list_projects",
        "create_project",
        "update_project",
        "list_allowed_origins",
        "add_allowed_origin",
        "remove_allowed_origin",
        "list_project_keys",
        "create_project_key",
        "revoke_project_key",
        "list_members",
        "create_invite",
        "list_integrations",
        "create_webhook",
        "list_deliveries",
        "retry_delivery",
        "list_sessions",
        "get_session",
        "update_session",
        "bulk_update_sessions",
        "get_session_issue_draft",
        "create_session_issue",
        "get_session_triage_counts",
        "list_session_comments",
        "create_session_comment",
        "update_session_comment",
        "list_audit_events",
    } <= names
    # What only a person can do, and what is too big for a chat, is not a tool.
    assert not names & {
        "create_org",
        "create_api_token",
        "revoke_api_token",
        "start_integration_oauth",
        "get_session_events",
        "get_session_media",
        "delete_project",
    }
    # An agent can see when tokens expire (`tokens:read`), and set a project up end to end.
    assert {"list_api_tokens", "get_install_snippet", "verify_install"} <= names
    assert DOCS <= names  # and the docs, which are not API operations
    assert names == set(mcp_module.tools_of(app)) | DOCS


async def test_a_tool_never_asks_for_the_org_and_its_schema_stands_alone(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, *ALL)
    tools = (await rpc(client, secret, "tools/list"))["result"]["tools"]
    for tool in tools:
        schema = tool["inputSchema"]
        assert schema["type"] == "object" and schema["additionalProperties"] is False, tool["name"]
        assert "org_id" not in schema["properties"], tool["name"]
        assert set(schema["required"]) <= set(schema["properties"]), tool["name"]
        text = json.dumps(schema)
        assert "$ref" not in text and '"title"' not in text, tool["name"]
        assert tool["description"].strip() and tool["annotations"]["title"], tool["name"]
    by_name = {t["name"]: t for t in tools}
    project = by_name["create_project"]["inputSchema"]
    assert set(project["properties"]) >= {"name", "allowedOrigins", "idempotencyKey"}
    assert project["required"] == ["name"]
    assert by_name["get_project"]["inputSchema"]["required"] == ["project_id"]
    assert by_name["remove_allowed_origin"]["inputSchema"]["required"] == ["project_id", "origin"]
    sessions = by_name["list_sessions"]["inputSchema"]["properties"]
    assert {"limit", "cursor", "project", "status"} <= set(sessions)
    assert by_name["list_sessions"]["inputSchema"]["required"] == []


async def test_destructive_tools_say_so_and_carry_the_hint(client: httpx.AsyncClient, world: World):
    secret, _ = await make_token(client, world, *ALL)
    tools = (await rpc(client, secret, "tools/list"))["result"]["tools"]
    destructive = {t["name"] for t in tools if t["annotations"]["destructiveHint"]}
    assert destructive == {
        "remove_member",
        "revoke_invite",
        "remove_allowed_origin",
        "revoke_project_key",
        "remove_integration",
        "disconnect_connection",
        "rotate_webhook_secret",
        "delete_session_comment",
    }
    for tool in tools:
        said = tool["description"].startswith("DESTRUCTIVE")
        assert said == (tool["name"] in destructive), tool["name"]
        annotations = tool["annotations"]
        assert annotations["readOnlyHint"] == (
            tool["name"].startswith(("list_", "get_"))
            or tool["name"] in ("verify_install", "search_docs")
        )
        # Only what reaches outside Showbug (Linear, GitHub, a webhook, a customer's page) is open-world.
        assert annotations["openWorldHint"] == (tool["name"] in OPEN_WORLD), tool["name"]
        if annotations["readOnlyHint"]:
            assert not annotations["destructiveHint"], tool["name"]
    revoke = next(t for t in tools if t["name"] == "revoke_project_key")
    assert "confirm with the user" in revoke["description"]
    assert "keys:write" in revoke["description"]


# --- calling them ------------------------------------------------------------------------------------


async def test_a_tool_call_is_a_real_api_call(client: httpx.AsyncClient, world: World):
    secret, _ = await make_token(client, world, *ALL)
    failed, text = await call(client, secret, "list_projects")
    assert not failed and {p["id"] for p in json.loads(text)["projects"]} == {
        world.a.project_id,
        world.a.project2_id,
    }
    failed, text = await call(
        client,
        secret,
        "create_project",
        {"name": "Agent project", "allowedOrigins": ["https://a.example"]},
    )
    created = json.loads(text)
    assert not failed and created["name"] == "Agent project" and len(created["keys"]) == 1
    row = await world.raw["projects"].find_one({"_id": created["id"]})
    assert row["org_id"] == world.a.org_id and row["allowed_origins"] == ["https://a.example"]
    pid = created["id"]
    failed, text = await call(
        client, secret, "add_allowed_origin", {"project_id": pid, "origin": "https://b.example"}
    )
    assert not failed and json.loads(text)["origins"] == ["https://a.example", "https://b.example"]
    failed, text = await call(
        client, secret, "remove_allowed_origin", {"project_id": pid, "origin": "https://a.example"}
    )
    assert not failed and json.loads(text)["origins"] == ["https://b.example"]
    failed, text = await call(client, secret, "list_sessions", {"limit": 2, "status": "ended"})
    body = json.loads(text)
    assert not failed and len(body["sessions"]) == 2 and body["nextCursor"] is None
    failed, text = await call(client, secret, "get_session", {"session_id": world.a.session_ids[1]})
    assert not failed and json.loads(text)["id"] == world.a.session_ids[1]


async def test_a_call_that_answers_204_says_ok(client: httpx.AsyncClient, world: World):
    secret, _ = await make_token(client, world, *ALL)
    failed, text = await call(
        client, secret, "create_invite", {"email": "z@x.example", "role": "member"}
    )
    invite_id = json.loads(text)["id"]
    failed, text = await call(client, secret, "revoke_invite", {"invite_id": invite_id})
    assert not failed and json.loads(text) == {"ok": True}
    assert (await world.raw["invites"].find_one({"_id": invite_id}))["status"] == "revoked"


async def test_creates_take_an_idempotency_key_through_the_tool(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, "projects:write")
    args = {"name": "Once", "idempotencyKey": "agent-run-42"}
    first = await call(client, secret, "create_project", args)
    again = await call(client, secret, "create_project", args)
    assert first == again and not first[0]
    assert await world.raw["projects"].count_documents({"name": "Once"}) == 1
    other = await call(
        client, secret, "create_project", {"name": "Different", "idempotencyKey": "agent-run-42"}
    )
    assert other[0] and "idempotency_key_reused" in other[1]


def failure(text: str) -> dict[str, Any]:
    """The error object of a failed call: the API's own shape, whatever raised it."""
    return json.loads(text)["error"]


async def test_bad_arguments_are_a_tool_error_that_says_what_to_fix(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, *ALL)
    failed, text = await call(client, secret, "get_project", {})
    assert failed and failure(text) == {
        "code": "invalid",
        "message": "`project_id` is required.",
        "field": "project_id",
    }
    failed, text = await call(
        client, secret, "get_project", {"project_id": "x", "org_id": "org_other"}
    )
    bad = failure(text)
    assert failed and bad["field"] == "org_id" and bad["allowed"] == ["project_id"]
    failed, text = await call(client, secret, "get_project", {"project_id": "prj_nope"})
    assert failed and failure(text)["code"] == "not_found"
    failed, text = await call(client, secret, "create_project", {"name": ""})
    assert failed and failure(text)["field"] == "name"
    failed, text = await call(client, secret, "create_project", {"name": "   "})
    assert failed and failure(text)["code"] == "invalid_name"
    failed, text = await call(client, secret, "get_project", {"project_id": "../../orgs"})
    assert (
        failed and failure(text)["field"] == "project_id"
    )  # not an id: refused before any path is built


async def test_a_wrong_type_is_a_type_error_not_a_not_found(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, *ALL)
    failed, text = await call(client, secret, "get_project", {"project_id": 42})
    error = failure(text)
    assert failed and error["code"] == "invalid" and error["field"] == "project_id"
    assert "must be a string" in error["message"] and "42" not in error["message"]
    failed, text = await call(client, secret, "list_sessions", {"status": "bogus"})
    error = failure(text)
    assert failed and error["field"] == "status"
    assert error["allowed"] == ["active", "ended", "abandoned"]
    failed, text = await call(client, secret, "list_sessions", {"limit": 100000})
    error = failure(text)
    assert failed and error["field"] == "limit" and error["allowed"] == {"min": 1, "max": 200}
    failed, text = await call(client, secret, "list_sessions", {"limit": "5"})
    assert failed and "whole number" in failure(text)["message"]
    failed, text = await call(client, secret, "list_sessions", {"limit": True})
    assert failed and failure(text)["field"] == "limit"
    failed, text = await call(
        client, secret, "create_project", {"name": "x", "allowedOrigins": "a"}
    )
    assert failed and failure(text)["field"] == "allowedOrigins"
    failed, text = await call(
        client, secret, "create_project", {"name": "x", "allowedOrigins": [1]}
    )
    assert failed and failure(text)["field"] == "allowedOrigins"
    assert await world.raw["projects"].count_documents({"name": "x"}) == 0


async def test_a_null_argument_is_one_left_out(client: httpx.AsyncClient, world: World):
    secret, _ = await make_token(client, world, *ALL)
    failed, text = await call(client, secret, "list_sessions", {"project": None, "cursor": None})
    assert not failed and json.loads(text)["sessions"]
    failed, text = await call(client, secret, "get_project", {"project_id": None})
    assert failed and failure(text)["field"] == "project_id"  # required: a null is no answer


async def test_ids_say_what_they_are_and_look_like(client: httpx.AsyncClient, world: World):
    secret, _ = await make_token(client, world, *ALL)
    tools = {t["name"]: t for t in (await rpc(client, secret, "tools/list"))["result"]["tools"]}
    project = tools["get_project"]["inputSchema"]["properties"]["project_id"]
    assert "prj_" in project["description"] and "listProjects" in project["description"]
    assert project["pattern"].startswith("^") and project["examples"][0].startswith("prj_")
    for name in ("get_session", "get_project", "revoke_project_key", "remove_member"):
        for arg, schema in tools[name]["inputSchema"]["properties"].items():
            if arg.endswith("_id"):
                assert schema["description"].strip() and "pattern" in schema, (name, arg)


async def test_the_tokens_scopes_and_creators_role_apply_to_tool_calls(
    client: httpx.AsyncClient, world: World
):
    reader, _ = await make_token(client, world, "projects:read")
    assert not (await call(client, reader, "list_projects"))[0]
    failed, text = await call(client, reader, "create_project", {"name": "Nope"})
    assert failed and json.loads(text)["error"]["code"] == "insufficient_scope"
    assert await world.raw["projects"].count_documents({"name": "Nope"}) == 0
    members, _ = await make_token(client, world, "members:write")
    failed, text = await call(
        client, members, "create_invite", {"email": "o@x.example", "role": "owner"}
    )
    assert failed and json.loads(text)["error"]["code"] == "owner_required"  # never above admin


async def test_a_token_reaches_only_its_own_org_through_mcp(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, *ALL)
    failed, text = await call(client, secret, "get_project", {"project_id": world.b.project_id})
    assert failed and json.loads(text)["error"]["code"] == "not_found"
    failed, text = await call(client, secret, "list_projects")
    assert all(p["id"].startswith("prj_alpha") for p in json.loads(text)["projects"])


async def test_what_a_tool_changes_is_attributed_to_the_token(
    client: httpx.AsyncClient, world: World
):
    secret, token_id = await make_token(client, world, "projects:write")
    await call(client, secret, "create_project", {"name": "By agent"})
    event = await world.raw["audit_events"].find_one({"meta.name": "By agent"})
    assert event["via"] == {"type": "api_token", "id": token_id}
    assert event["actor"] == {"type": "user", "id": world.a.user_id}


async def test_tool_calls_spend_the_tokens_rate_limit_and_the_protocol_does_not(
    services: Services, world: World
):
    limited = dataclasses.replace(services, token_limiter=RateLimiter(2, monotonic=lambda: 0.0))
    async with api_client(make_platform_app(limited)) as client:
        secret, _ = await make_token(client, world, "projects:read")
        for _ in range(5):  # initialize, tools/list and ping cost nothing
            await rpc(client, secret, "tools/list")
            await rpc(client, secret, "ping")
        assert not (await call(client, secret, "list_projects"))[0]
        assert not (await call(client, secret, "list_projects"))[0]
        failed, text = await call(client, secret, "list_projects")
        assert failed and json.loads(text)["error"]["code"] == "rate_limited"


async def test_a_huge_answer_is_an_error_that_says_how_to_ask_for_less(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
):
    secret, _ = await make_token(client, world, "projects:read")
    monkeypatch.setattr(mcp_module, "MAX_RESULT_CHARS", 120)
    failed, text = await call(client, secret, "list_projects")
    error = failure(text)  # whole JSON, never half of it
    assert failed and error["code"] == "too_large"
    assert "`limit`" in error["message"] and "`cursor`" in error["message"]
    answer = (await rpc(client, secret, "tools/call", {"name": "list_projects"}))["result"]
    assert "structuredContent" not in answer


async def test_an_agent_is_offered_only_the_tools_its_token_can_use(
    client: httpx.AsyncClient, world: World
):
    async def offered(token: str) -> set[str]:
        tools = (await rpc(client, token, "tools/list"))["result"]["tools"]
        return {t["name"] for t in tools}

    reader, _ = await make_token(client, world, "projects:read", "sessions:read")
    assert DOCS <= await offered(reader)
    assert await offered(reader) - DOCS == {
        "get_me",  # needs no scope
        "list_projects",
        "get_project",
        "list_allowed_origins",
        "get_install_snippet",
        "verify_install",
        "list_sessions",
        "get_session",
        "get_session_triage_counts",
    }
    writer, _ = await make_token(client, world, "projects:write")  # write implies read
    assert await offered(writer) - DOCS == {
        "get_me",
        "list_projects",
        "get_project",
        "update_project",
        "create_project",
        "list_allowed_origins",
        "add_allowed_origin",
        "remove_allowed_origin",
        "get_install_snippet",
        "verify_install",
    }
    # Not being listed is a courtesy to the agent, not the lock: the API still decides on every call.
    failed, text = await call(client, reader, "create_project", {"name": "Hidden"})
    assert failed and json.loads(text)["error"]["code"] == "insufficient_scope"
    assert await world.raw["projects"].count_documents({"name": "Hidden"}) == 0


# --- what an agent gets back -----------------------------------------------------------------------


async def test_an_answer_is_compact_json_and_also_structured(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, *ALL)
    tools = {t["name"]: t for t in (await rpc(client, secret, "tools/list"))["result"]["tools"]}
    assert tools["list_projects"]["outputSchema"]["properties"]["projects"]["type"] == "array"
    assert "$ref" not in json.dumps(tools["list_projects"]["outputSchema"])
    assert "outputSchema" in tools["get_me"] and "outputSchema" in tools["get_install_snippet"]
    answer = (await rpc(client, secret, "tools/call", {"name": "list_projects"}))["result"]
    text = answer["content"][0]["text"]
    assert not answer["isError"] and "\n" not in text and ": " not in text.split('"name"')[0]
    assert answer["structuredContent"] == json.loads(text)
    # An error is not shaped like a success, so it carries no structured content.
    failed = await rpc(client, secret, "tools/call", {"name": "get_project", "arguments": {}})
    assert failed["result"]["isError"] and "structuredContent" not in failed["result"]
    # A 204 and a list that is not an object have no schema to match.
    assert "outputSchema" not in tools["remove_member"]


async def test_list_sessions_answers_summaries_unless_asked_for_more(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, "sessions:read")
    summary = {
        "id", "projectId", "status", "title", "severity", "url", "startedAt", "endedAt",
        "ticketStatus", "ticketUrl", "triage", "assigneeId", "priority",
    }  # fmt: skip
    failed, text = await call(client, secret, "list_sessions", {"limit": 2})
    rows = json.loads(text)["sessions"]
    assert not failed and rows and all(set(row) == summary for row in rows)
    failed, text = await call(client, secret, "list_sessions", {"limit": 1, "view": "full"})
    assert not failed and "transcript" in json.loads(text)["sessions"][0]
    failed, text = await call(
        client, secret, "list_sessions", {"limit": 1, "fields": "title,usage"}
    )
    assert not failed and set(json.loads(text)["sessions"][0]) == {"id", "title", "usage"}
    failed, text = await call(client, secret, "list_sessions", {"fields": "title,nope"})
    error = failure(text)
    assert failed and error["code"] == "invalid_fields" and "transcript" in error["allowed"]
    tools = {t["name"]: t for t in (await rpc(client, secret, "tools/list"))["result"]["tools"]}
    sessions = tools["list_sessions"]["outputSchema"]["properties"]["sessions"]["items"]
    assert sessions["required"] == ["id"]  # trimmed rows still match the schema


async def test_every_answer_says_how_much_of_the_budget_is_left(services: Services, world: World):
    clock = [0.0]
    limited = dataclasses.replace(
        services, token_limiter=RateLimiter(10, monotonic=lambda: clock[0])
    )
    async with api_client(make_platform_app(limited)) as client:
        secret, _ = await make_token(client, world, "projects:read")
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        first = await client.post("/mcp", json=message, headers=bearer(secret))
        assert (
            first.headers["RateLimit-Limit"] == "10"
            and first.headers["RateLimit-Remaining"] == "10"
        )
        call_message = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "list_projects", "arguments": {}},
        }
        spent = await client.post("/mcp", json=call_message, headers=bearer(secret))
        assert spent.headers["RateLimit-Remaining"] == "9"  # the call's own number
        peeked = await client.post("/mcp", json=message, headers=bearer(secret))
        assert peeked.headers["RateLimit-Remaining"] == "9"  # asking costs nothing


async def test_an_agent_can_get_the_install_snippet_with_this_servers_addresses(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, "projects:read")
    failed, text = await call(
        client,
        secret,
        "get_install_snippet",
        {"project_id": world.a.project_id, "framework": "react"},
    )
    snippet = json.loads(text)
    assert not failed and snippet["framework"] == "react" and snippet["snippet"] == snippet["react"]
    # The in-process call carries the caller's own host, so the snippet names the address the agent used.
    assert snippet["apiUrl"] == "http://test"
    assert snippet["loaderUrl"].endswith("/sdk/loader.js") and snippet["publicKey"].startswith(
        "pk_"
    )
    failed, text = await call(
        client,
        secret,
        "get_install_snippet",
        {"project_id": world.a.project_id, "framework": "vue"},
    )
    assert failed and failure(text)["allowed"] == ["html", "next-app", "react"]


async def test_a_tool_that_returns_a_secret_says_to_store_it(
    client: httpx.AsyncClient, world: World
):
    secret, _ = await make_token(client, world, *ALL)
    tools = {t["name"]: t for t in (await rpc(client, secret, "tools/list"))["result"]["tools"]}
    for name in ("create_webhook", "rotate_webhook_secret", "create_invite", "resend_invite"):
        assert "secret store" in tools[name]["description"], name
    assert "secret store" not in tools["create_project"]["description"]
    initialized = (await rpc(client, secret, "initialize", {}))["result"]["instructions"]
    assert "secret store" in initialized and "get_install_snippet" in initialized


async def test_a_local_tool_is_offered_to_every_token_and_answers_in_process(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
):
    from app.tenancy.errors import Invalid

    async def echo(app: FastAPI, actor: Any, args: dict[str, Any]) -> dict[str, Any]:
        if args["word"] == "bad":
            raise Invalid("invalid_name", field="word", allowed=["good"])
        return {"echo": args["word"], "org": actor.api_token.org_id}

    tool = mcp_module.LocalTool(
        name="echo_word",
        title="Echo a word",
        description="Says it back.",
        schema={
            "type": "object",
            "properties": {"word": {"type": "string", "maxLength": 5}},
            "required": ["word"],
            "additionalProperties": False,
        },
        handler=echo,
        output_schema={"type": "object"},
        open_world=True,
    )
    monkeypatch.setitem(mcp_module.LOCAL_TOOLS, tool.name, tool)
    nothing, _ = await make_token(client, world, "org:read")  # the least a token can hold
    listed = {t["name"]: t for t in (await rpc(client, nothing, "tools/list"))["result"]["tools"]}
    assert listed["echo_word"]["annotations"] == {
        "title": "Echo a word",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    }
    result = (
        await rpc(client, nothing, "tools/call", {"name": "echo_word", "arguments": {"word": "hi"}})
    )["result"]
    assert not result["isError"] and result["structuredContent"] == {
        "echo": "hi",
        "org": world.a.org_id,
    }
    failed, text = await call(client, nothing, "echo_word", {"word": "bad"})
    assert failed and failure(text) == {
        "code": "invalid_name",
        "message": "A name must be 1 to 120 characters (80 for a token name).",
        "field": "word",
        "allowed": ["good"],
    }
    failed, text = await call(client, nothing, "echo_word", {"word": "toolongword"})
    assert failed and failure(text)["allowed"] == {"maxLength": 5}
    failed, text = await call(client, nothing, "echo_word", {})
    assert failed and failure(text)["field"] == "word"
