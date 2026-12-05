"""
`/api/v1/openapi.json`: the machine API's published contract.

The operation list below is that contract. Changing it (a rename, a removal, a new path) must be a decision, so
the test fails until someone edits this list on purpose; the CLI's commands and the MCP tools are named after
these ids. The rest of the file checks that the document is complete and honest: every operation is described, every
reference resolves, errors are all one shape, the document and the routes agree about what exists, and the answers
real requests get parse with the models the document uses to describe them.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from app_kit import api_client, assert_error, bearer, make_platform_app, make_settings
from pydantic import TypeAdapter
from tenancy_kit import NOW, World, add_member

from app import api_models as m
from app.main import create_app
from app.openapi import management_routes
from app.state import Services
from app.tenancy import scopes
from app.tenancy.dashboard_auth import ROLES

ORG = "/api/v1/orgs/{org_id}"
PROJECT = f"{ORG}/projects/{{project_id}}"
INTEGRATIONS = f"{PROJECT}/integrations"
CONNECTIONS = f"{ORG}/connections"


async def seed_connection(world: World) -> str:
    """A Linear connection, seeded with the raw driver (the fake provider answers 500 to everything)."""
    from app.tenancy.ids import new_id

    row = {
        "_id": new_id("con"),
        "org_id": world.a.org_id,
        "kind": "linear",
        "auth": "api_key",
        "status": "active",
        "account": {"id": "o1", "name": "Acme"},
        "config": {},
        "health": {},
        "created_at": NOW,
        "updated_at": NOW,
    }
    await world.raw["connections"].insert_one(row)
    return str(row["_id"])


# (method, path, operationId): the published contract.
CONTRACT = {
    ("GET", "/api/v1/me", "getMe"),
    ("POST", "/api/v1/orgs", "createOrg"),
    ("GET", ORG, "getOrg"),
    ("PATCH", ORG, "renameOrg"),
    ("GET", f"{ORG}/members", "listMembers"),
    ("PATCH", f"{ORG}/members/{{user_id}}", "changeMemberRole"),
    ("DELETE", f"{ORG}/members/{{user_id}}", "removeMember"),
    ("GET", f"{ORG}/invites", "listInvites"),
    ("POST", f"{ORG}/invites", "createInvite"),
    ("POST", f"{ORG}/invites/{{invite_id}}/resend", "resendInvite"),
    ("DELETE", f"{ORG}/invites/{{invite_id}}", "revokeInvite"),
    ("GET", f"{ORG}/audit", "listAuditEvents"),
    ("GET", f"{ORG}/tokens", "listApiTokens"),
    ("POST", f"{ORG}/tokens", "createApiToken"),
    ("DELETE", f"{ORG}/tokens/{{token_id}}", "revokeApiToken"),
    ("GET", f"{ORG}/projects", "listProjects"),
    ("POST", f"{ORG}/projects", "createProject"),
    ("GET", PROJECT, "getProject"),
    ("PATCH", PROJECT, "updateProject"),
    ("GET", f"{PROJECT}/origins", "listAllowedOrigins"),
    ("POST", f"{PROJECT}/origins", "addAllowedOrigin"),
    ("DELETE", f"{PROJECT}/origins", "removeAllowedOrigin"),
    ("GET", f"{PROJECT}/keys", "listProjectKeys"),
    ("GET", f"{PROJECT}/install", "getInstallSnippet"),
    ("POST", f"{PROJECT}/keys", "createProjectKey"),
    ("DELETE", f"{PROJECT}/keys/{{key_id}}", "revokeProjectKey"),
    ("GET", INTEGRATIONS, "listIntegrations"),
    ("GET", f"{INTEGRATIONS}/deliveries", "listDeliveries"),
    ("POST", f"{INTEGRATIONS}/deliveries/{{delivery_id}}/retry", "retryDelivery"),
    ("GET", CONNECTIONS, "listConnections"),
    ("POST", f"{CONNECTIONS}/{{provider}}/oauth", "startConnectionOAuth"),
    ("POST", f"{CONNECTIONS}/linear/api-key", "connectLinearApiKey"),
    ("POST", f"{CONNECTIONS}/github/pat", "connectGithubToken"),
    ("GET", f"{CONNECTIONS}/{{connection_id}}/options", "listConnectionOptions"),
    ("POST", f"{CONNECTIONS}/{{connection_id}}/test", "testConnection"),
    ("DELETE", f"{CONNECTIONS}/{{connection_id}}", "disconnectConnection"),
    ("POST", INTEGRATIONS, "createIntegration"),
    ("POST", f"{INTEGRATIONS}/webhook", "createWebhook"),
    ("PATCH", f"{INTEGRATIONS}/{{destination_id}}", "updateIntegration"),
    ("DELETE", f"{INTEGRATIONS}/{{destination_id}}", "removeIntegration"),
    ("POST", f"{INTEGRATIONS}/{{destination_id}}/test", "testIntegration"),
    ("POST", f"{INTEGRATIONS}/{{destination_id}}/test-issue", "sendTestIssue"),
    ("POST", f"{INTEGRATIONS}/{{destination_id}}/rotate-secret", "rotateWebhookSecret"),
    ("GET", f"{ORG}/sessions", "listSessions"),
    ("GET", f"{ORG}/sessions/{{session_id}}", "getSession"),
    ("GET", f"{ORG}/sessions/{{session_id}}/events", "getSessionEvents"),
    ("GET", f"{ORG}/sessions/{{session_id}}/media", "getSessionMedia"),
    ("POST", f"{ORG}/sessions/{{session_id}}/ticket/retry", "retrySessionTickets"),
    ("DELETE", f"{ORG}/sessions/{{session_id}}", "deleteSession"),
    ("GET", f"{ORG}/sessions/counts", "getSessionTriageCounts"),
    ("POST", f"{ORG}/sessions/bulk", "bulkUpdateSessions"),
    ("PATCH", f"{ORG}/sessions/{{session_id}}", "updateSession"),
    ("GET", f"{ORG}/views", "listSavedViews"),
    ("POST", f"{ORG}/views", "createSavedView"),
    ("PATCH", f"{ORG}/views/{{view_id}}", "updateSavedView"),
    ("DELETE", f"{ORG}/views/{{view_id}}", "deleteSavedView"),
    ("GET", f"{ORG}/sessions/facets", "listSessionFacets"),
    ("GET", f"{ORG}/stats", "getOrgStats"),
    ("GET", f"{ORG}/usage", "getUsage"),
    ("POST", f"{INTEGRATIONS}/slack", "createSlackIntegration"),
    ("GET", f"{ORG}/sessions/{{session_id}}/comments", "listSessionComments"),
    ("POST", f"{ORG}/sessions/{{session_id}}/comments", "createSessionComment"),
    ("PATCH", f"{ORG}/sessions/{{session_id}}/comments/{{comment_id}}", "updateSessionComment"),
    ("DELETE", f"{ORG}/sessions/{{session_id}}/comments/{{comment_id}}", "deleteSessionComment"),
    ("GET", f"{ORG}/notifications/preferences", "getNotificationPreferences"),
    ("PUT", f"{ORG}/notifications/preferences", "updateNotificationPreferences"),
}
DESTRUCTIVE = {
    "removeMember",
    "revokeInvite",
    "revokeApiToken",
    "removeAllowedOrigin",
    "revokeProjectKey",
    "removeIntegration",
    "disconnectConnection",
    "rotateWebhookSecret",
    "deleteSession",
    "deleteSavedView",
    "deleteSessionComment",
}


@pytest_asyncio.fixture
async def client(services: Services) -> AsyncIterator[httpx.AsyncClient]:
    async with api_client(make_platform_app(services)) as http:
        yield http


async def document(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    return response.json()


def operations(doc: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (method.upper(), path, op)
        for path, item in doc["paths"].items()
        for method, op in item.items()
    ]


# --- the document ------------------------------------------------------------------------------------


async def test_the_published_operations_are_the_contract(client: httpx.AsyncClient):
    doc = await document(client)
    published = {(method, path, op["operationId"]) for method, path, op in operations(doc)}
    assert published == CONTRACT
    assert len({op["operationId"] for _, _, op in operations(doc)}) == len(CONTRACT)


async def test_the_document_is_openapi_3_1_and_says_who_it_is_for(client: httpx.AsyncClient):
    doc = await document(client)
    assert doc["openapi"].startswith("3.1")
    assert doc["info"]["title"] == "Showbug API" and doc["info"]["version"] == "1.0.0"
    assert (
        "Idempotency-Key" in doc["info"]["description"]
        and "RateLimit" in doc["info"]["description"]
    )
    assert [s["url"] for s in doc["servers"]][0] == "https://api.showbugai.com"
    scheme = doc["components"]["securitySchemes"]["bearerAuth"]
    assert (scheme["type"], scheme["scheme"]) == ("http", "bearer")
    assert doc["security"] == [{"bearerAuth": []}]
    assert {t["name"] for t in doc["tags"]} >= {"Projects", "API tokens", "Sessions"}


async def test_every_operation_is_described(client: httpx.AsyncClient):
    doc = await document(client)
    tags = {t["name"] for t in doc["tags"]}
    for method, path, op in operations(doc):
        label = f"{method} {path}"
        assert op["summary"].strip() and not op["summary"].endswith("."), label
        assert len(op["tags"]) == 1 and op["tags"][0] in tags, label
        assert op["x-required-role"] in (*ROLES, None), label
        scope = op["x-required-scope"]
        assert scope is None or scope in scopes.SCOPES, label
        if scope is None and op.get("x-session-only"):
            assert op["x-required-role"] == "admin" or path == "/api/v1/orgs", label
        # Path parameters are all declared, and an operation that takes a body shows its schema.
        declared = {p["name"] for p in op.get("parameters", []) if p["in"] == "path"}
        in_path = {part[1:-1] for part in path.split("/") if part.startswith("{")}
        assert declared == in_path, label
        if method in ("POST", "PATCH", "PUT") and op["operationId"] in BODY_OPERATIONS:
            content = op["requestBody"]["content"]["application/json"]
            assert content["schema"]["$ref"].startswith("#/components/schemas/"), label
        assert op["responses"], label


# The operations that take a JSON body, by id.
BODY_OPERATIONS = {
    "createOrg",
    "renameOrg",
    "changeMemberRole",
    "createInvite",
    "createApiToken",
    "createProject",
    "updateProject",
    "addAllowedOrigin",
    "createProjectKey",
    "connectLinearApiKey",
    "connectGithubToken",
    "createIntegration",
    "createWebhook",
    "updateIntegration",
    "updateSession",
    "bulkUpdateSessions",
    "createSavedView",
    "updateSavedView",
    "createSlackIntegration",
    "createSessionComment",
    "updateSessionComment",
    "updateNotificationPreferences",
}


async def test_every_reference_resolves_and_every_request_model_is_used(client: httpx.AsyncClient):
    doc = await document(client)
    refs: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "$ref" in node:
                refs.add(node["$ref"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(doc)
    schemas = doc["components"]["schemas"]
    assert refs, "the document references nothing?"
    for ref in refs:
        assert ref.startswith("#/components/schemas/"), ref
        assert ref.rsplit("/", 1)[1] in schemas, ref
    used = {name for ref in refs if (name := ref.rsplit("/", 1)[1])}
    for model in m.REQUEST_MODELS:
        assert model.__name__ in used, f"{model.__name__} is described but no operation takes it"
    assert not {"HTTPValidationError", "ValidationError"} & set(schemas)  # a different error shape


async def test_every_failure_is_documented_in_the_one_error_shape(client: httpx.AsyncClient):
    doc = await document(client)
    for method, path, op in operations(doc):
        responses = op["responses"]
        label = f"{method} {path}"
        for status in ("401", "403", "404", "429"):
            assert status in responses, (label, status)
        if method != "GET":
            assert "409" in responses, label
        for status, response in responses.items():
            if status.startswith(("4", "5")):
                schema = response["content"]["application/json"]["schema"]
                assert schema == {"$ref": "#/components/schemas/Error"}, (label, status)
                example = response["content"]["application/json"]["example"]["error"]
                assert set(example) == {"code", "message"}
    error = doc["components"]["schemas"]["Error"]
    assert error["required"] == ["error"]
    assert set(doc["components"]["schemas"]["ErrorBody"]["properties"]) == {"code", "message"}


async def test_destructive_operations_say_so_and_only_they_do(client: httpx.AsyncClient):
    doc = await document(client)
    flagged = {op["operationId"] for _, _, op in operations(doc) if op.get("x-destructive")}
    assert flagged == DESTRUCTIVE
    assert all(
        op["operationId"] in flagged for method, _, op in operations(doc) if method == "DELETE"
    )


async def test_creates_document_the_idempotency_header(client: httpx.AsyncClient):
    doc = await document(client)
    takes_key = {
        op["operationId"]
        for _, _, op in operations(doc)
        if any(
            p["name"] == "Idempotency-Key" and p["in"] == "header" for p in op.get("parameters", [])
        )
    }
    assert {
        "createProject",
        "createProjectKey",
        "createInvite",
        "createWebhook",
        "createIntegration",
        "connectLinearApiKey",
        "connectGithubToken",
        "createSavedView",
    } <= takes_key
    assert not {"listProjects", "getProject", "updateProject", "createApiToken"} & takes_key


async def test_lists_that_grow_document_their_paging(client: httpx.AsyncClient):
    doc = await document(client)
    by_id = {op["operationId"]: op for _, _, op in operations(doc)}
    for name in ("listSessions", "listAuditEvents", "listDeliveries"):
        params = {p["name"]: p for p in by_id[name]["parameters"] if p["in"] == "query"}
        assert {"limit", "cursor"} <= set(params), name
        limit = params["limit"]["schema"]
        assert (limit["anyOf"][0]["minimum"], limit["anyOf"][0]["maximum"]) == (1, 200), name
        schema = doc["components"]["schemas"]
        response = by_id[name]["responses"]["200"]["content"]["application/json"]["schema"]
        model = schema[response["$ref"].rsplit("/", 1)[1]]
        assert "nextCursor" in model["properties"], name


async def test_the_document_is_served_public_cacheable_and_identical_each_time(
    client: httpx.AsyncClient,
):
    first = await client.get("/api/v1/openapi.json")  # no credentials at all
    second = await client.get("/api/v1/openapi.json")
    assert first.status_code == 200 and first.text == second.text
    assert first.headers["cache-control"] == "public, max-age=300"
    assert first.headers["access-control-allow-origin"] == "*"
    assert first.headers["content-type"].startswith("application/json")


async def test_documented_routes_are_exactly_the_routes_that_declare_an_operation(
    services: Services,
):
    app = make_platform_app(services)
    declared = {r.operation_id for r in management_routes(app)}
    async with api_client(app) as http:
        doc = await document(http)
    assert declared == {op["operationId"] for _, _, op in operations(doc)}
    # The widget's data plane, the sign-in flows, the health checks and /mcp stay out of it.
    for path in doc["paths"]:
        assert not path.startswith(("/api/v1/sessions", "/api/v1/storage", "/api/v1/auth")), path
        assert path not in ("/healthz", "/readyz", "/mcp", "/api/v1/openapi.json"), path
        assert not path.startswith(("/api/v1/invites/", "/api/v1/integrations")), path


@pytest.mark.blocking_data_plane  # building the real app opens the data plane's sqlite store
async def test_the_real_app_serves_only_the_curated_document(tmp_path):
    app = create_app(make_settings(tmp_path))
    async with api_client(app) as http:
        for generated in ("/openapi.json", "/docs", "/redoc"):
            assert (await http.get(generated)).status_code == 404, generated
        doc = (await http.get("/api/v1/openapi.json")).json()
    assert {(m_, p, o["operationId"]) for m_, p, o in operations(doc)} == CONTRACT


# --- real answers match their descriptions ---------------------------------------------------------


def check(model: Any, response: httpx.Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return TypeAdapter(model).validate_python(response.json())


async def test_real_answers_parse_with_the_models_that_describe_them(
    client: httpx.AsyncClient, world: World
):
    """
    Every model forbids unknown fields, so this fails when a view gains, loses or renames a field without the
    document being told, and when the document promises a field a view does not send.
    """
    auth = bearer(world.a.token)
    org = f"/api/v1/orgs/{world.a.org_id}"
    project = f"{org}/projects/{world.a.project_id}"
    hooks = f"{project}/integrations"
    member = await add_member(world.raw, world.a, "member")

    async def get(url: str, **kw: Any) -> httpx.Response:
        return await client.get(url, headers=auth, **kw)

    check(m.Me, await get("/api/v1/me"))
    check(m.Org, await get(org))
    check(m.Org, await client.patch(org, json={"name": "Renamed"}, headers=auth))
    check(m.Members, await get(f"{org}/members"))
    role = await client.patch(
        f"{org}/members/{member.user_id}", json={"role": "viewer"}, headers=auth
    )
    check(m.RoleChanged, role)
    invite = await client.post(
        f"{org}/invites", json={"email": "n@x.example", "role": "member"}, headers=auth
    )
    check(m.CreatedInvite, invite, 201)
    check(m.Invites, await get(f"{org}/invites"))
    check(m.AuditEvents, await get(f"{org}/audit"))
    check(m.Projects, await get(f"{org}/projects"))
    made = await client.post(f"{org}/projects", json={"name": "Contract"}, headers=auth)
    new_id = check(m.ProjectWithKeys, made, 201).id
    check(m.ProjectWithKeys, await get(f"{org}/projects/{new_id}"))
    patched = await client.patch(
        f"{org}/projects/{new_id}",
        json={"reviewRequired": True, "limits": {"max_session_seconds": 60}},
        headers=auth,
    )
    check(m.ProjectWithKeys, patched)
    check(m.Origins, await get(f"{project}/origins"))
    added = await client.post(
        f"{project}/origins", json={"origin": "https://c.example"}, headers=auth
    )
    check(m.Origins, added)
    check(m.ProjectKeys, await get(f"{project}/keys"))
    key = check(
        m.ProjectKey, await client.post(f"{project}/keys", json={"label": "x"}, headers=auth), 201
    )
    check(m.ProjectKey, await client.delete(f"{project}/keys/{key.id}", headers=auth))
    check(m.Integrations, await get(hooks))
    conn = await seed_connection(world)
    check(m.Connections, await get(f"{org}/connections"))
    check(m.TestResult, await client.post(f"{org}/connections/{conn}/test", headers=auth))
    created = await client.post(
        hooks,
        json={"kind": "linear", "connectionId": conn, "teamId": "team-1", "teamName": "Core"},
        headers=auth,
    )
    check(m.Destination, created, 201)
    check(m.Connections, await get(f"{org}/connections"))  # now used by the project
    assert (await client.delete(f"{hooks}/{created.json()['id']}", headers=auth)).status_code == 204
    assert (await client.delete(f"{org}/connections/{conn}", headers=auth)).status_code == 204
    hook = await client.post(
        hooks + "/webhook", json={"url": "https://127.0.0.1:9/in"}, headers=auth
    )
    dest = check(m.WebhookSecret, hook, 201).destination.id
    check(
        m.Destination,
        await client.patch(f"{hooks}/{dest}", json={"status": "paused"}, headers=auth),
    )
    check(m.TestResult, await client.post(f"{hooks}/{dest}/test", headers=auth))
    check(m.WebhookSecret, await client.post(f"{hooks}/{dest}/rotate-secret", headers=auth))
    check(m.Deliveries, await get(f"{hooks}/deliveries"))
    assert (await client.delete(f"{hooks}/{dest}", headers=auth)).status_code == 204
    check(m.Sessions, await get(f"{org}/sessions"))
    check(m.SessionDetail, await get(f"{org}/sessions/{world.a.session_ids[1]}"))
    check(list[dict[str, Any]], await get(f"{org}/sessions/{world.a.session_ids[1]}/events"))
    retry = await client.post(f"{org}/sessions/{world.a.session_ids[1]}/ticket/retry", headers=auth)
    check(m.TicketRetry, retry)
    token = await client.post(
        f"{org}/tokens", json={"name": "t", "scopes": ["org:read"]}, headers=auth
    )
    created = check(m.CreatedApiToken, token, 201)
    check(m.ApiTokens, await get(f"{org}/tokens"))
    check(m.ApiToken, await client.delete(f"{org}/tokens/{created.id}", headers=auth))
    assert (await client.delete(f"{org}/members/{member.user_id}", headers=auth)).status_code == 204
    revoke = await client.delete(f"{org}/invites/{json.loads(invite.text)['id']}", headers=auth)
    assert revoke.status_code == 204


async def test_failures_parse_as_the_documented_error(client: httpx.AsyncClient, world: World):
    org = f"/api/v1/orgs/{world.a.org_id}"
    cases = [
        (await client.get("/api/v1/me"), 401),
        (await client.get(f"/api/v1/orgs/{world.b.org_id}", headers=bearer(world.a.token)), 404),
        (await client.post(f"{org}/projects", json={}, headers=bearer(world.a.token)), 422),
        (await client.get(f"{org}/sessions?limit=0", headers=bearer(world.a.token)), 422),
    ]
    viewer = await add_member(world.raw, world.a, "viewer")
    cases.append(
        (
            await client.post(f"{org}/projects", json={"name": "x"}, headers=bearer(viewer.token)),
            403,
        )
    )
    for response, status in cases:
        error = check(m.Error, response, status)
        assert error.error.code and error.error.message
    assert_error(cases[0][0], 401, "unauthenticated")
