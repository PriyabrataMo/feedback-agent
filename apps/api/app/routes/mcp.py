"""
MCP (Model Context Protocol) over HTTP, so an AI agent such as Claude Code or Cursor can run a Showbug
account with the same API token as everything else.

`POST /mcp` is stateless streamable HTTP: JSON-RPC in, JSON out, no session to keep. The tools are the machine
API's operations a token can call, derived from the OpenAPI document (app/openapi.py), so there is one place
that says what exists and the tool list cannot drift from the API. A call runs the real route in process with
the caller's own Authorization header: scopes, roles, the rate limit, idempotency and the audit log's `via`
are exactly those of a direct call. Operations only a signed-in person can do (tokens, OAuth) are not tools.

The token's organisation is implied, so tools never take an `org_id`.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import quote

import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from ..api_errors import error_body
from ..mcp_args import check_arguments
from ..openapi import API_VERSION, operation_name
from ..state import ServicesDep
from ..tenancy import scopes as token_scopes
from ..tenancy.dashboard_auth import Actor, authenticate
from ..tenancy.errors import DomainError, Unauthenticated

PROTOCOLS: Final = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_MESSAGE_BYTES: Final = 65_536
MAX_RESULT_CHARS: Final = 100_000

router = APIRouter()

_CHALLENGE: Final = {"WWW-Authenticate": 'Bearer realm="showbug"'}
_ID_TYPES: Final = (str, int)
# What a tool call tells the client about the token's budget, taken from the real call's answer.
_RATE_HEADERS: Final = ("RateLimit-Limit", "RateLimit-Remaining", "RateLimit-Reset", "Retry-After")


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# --- the tools --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    method: str
    path: str
    path_args: tuple[str, ...]
    query_args: tuple[str, ...]
    body_args: tuple[str, ...]
    has_body: bool
    headers: dict[str, str]  # argument -> header, e.g. idempotencyKey -> Idempotency-Key
    required: tuple[str, ...]
    description: str
    schema: dict[str, Any]
    annotations: dict[str, Any]
    scope: str | None  # what a token must hold to use it; None: any token
    output_schema: dict[str, Any] | None  # the shape of a successful answer, when it is an object
    defaults: dict[str, Any]  # arguments filled in when the agent leaves them out (`view: summary`)

    @property
    def arguments(self) -> set[str]:
        return {*self.path_args, *self.query_args, *self.body_args, *self.headers}

    def offered_to(self, granted: frozenset[str]) -> bool:
        """An agent is shown only the tools its token can use, so it does not spend calls on forbidden ones."""
        return self.scope is None or token_scopes.allows(granted, self.scope)

    def definition(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "name": self.name,
            "title": self.annotations["title"],
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": self.annotations,
        }
        if self.output_schema is not None:
            found["outputSchema"] = self.output_schema
        return found


def _inline(node: Any, doc: dict[str, Any], depth: int = 0) -> Any:
    """A schema with its `$ref`s replaced and its titles dropped, so a tool's input schema stands alone."""
    if depth > 8:
        return {}
    if isinstance(node, list):
        return [_inline(item, doc, depth + 1) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        target = doc["components"]["schemas"][node["$ref"].rsplit("/", 1)[-1]]
        return _inline(target, doc, depth + 1)
    return {k: _inline(v, doc, depth + 1) for k, v in node.items() if k != "title"}


def _tool(path: str, method: str, op: dict[str, Any], doc: dict[str, Any]) -> Tool:
    properties: dict[str, Any] = {}
    required: list[str] = []
    path_args: list[str] = []
    query_args: list[str] = []
    headers: dict[str, str] = {}
    for param in op.get("parameters", []):
        name, where = param["name"], param["in"]
        arg = name
        if where == "path" and name != "org_id":
            path_args.append(name)
        elif where == "query":
            query_args.append(name)
        elif where == "header" and name.lower() == "idempotency-key":
            arg = "idempotencyKey"
            headers[arg] = name
        else:
            continue
        properties[arg] = {
            **_inline(param.get("schema", {}), doc),
            "description": param.get("description", ""),
        }
        if param.get("required"):
            required.append(arg)
    body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
    body_args: list[str] = []
    if body is not None:
        resolved = _inline(body, doc)
        for field, schema in resolved.get("properties", {}).items():
            properties[field] = schema
            body_args.append(field)
        required += resolved.get("required", [])
    destructive = bool(op.get("x-destructive"))
    read_only = method == "get" or bool(
        op.get("x-read-only")
    )  # a check that is a POST changes nothing
    scope, role = op.get("x-required-scope"), op.get("x-required-role")
    text = [f"{op['summary']}."]
    if op.get("description"):
        text.append(op["description"])
    if op.get("x-secret-once"):
        text.append(
            "The answer holds a secret that is shown only once: write it to the user's secret store "
            "before you do anything else."
        )
    if scope:
        text.append(f"Needs the `{scope}` scope and the {role} role or higher.")
    if destructive:
        text.insert(0, "DESTRUCTIVE, cannot be undone: confirm with the user before calling.")
    return Tool(
        name=operation_name(op["operationId"]),
        method=method.upper(),
        path=path,
        path_args=tuple(path_args),
        query_args=tuple(query_args),
        body_args=tuple(body_args),
        has_body=body is not None,
        headers=headers,
        required=tuple(required),
        description=" ".join(text),
        schema={
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
        annotations={
            "title": op["summary"],
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": read_only or method == "delete",
            "openWorldHint": bool(
                op.get("x-open-world")
            ),  # it calls Linear, GitHub, a webhook or a page
        },
        scope=scope,
        output_schema=_output_schema(op, doc),
        defaults=dict(op.get("x-mcp-defaults") or {}),
    )


def _output_schema(op: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any] | None:
    """The documented shape of a success, for clients that check `structuredContent`. Only an object can be one."""
    for status in ("200", "201", "202"):
        found = (
            op.get("responses", {})
            .get(status, {})
            .get("content", {})
            .get("application/json", {})
            .get("schema")
        )
        if found is not None:
            inline = _inline(found, doc)
            return inline if inline.get("type") == "object" else None
    return None


type LocalHandler = Callable[[FastAPI, Actor, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class LocalTool:
    """
    A tool that is not an API operation, answered in this process for every token (searching the docs, say).
    `handler(app, actor, arguments)` returns a JSON object, which is the tool's structured result; it raises a
    DomainError for a failure the caller should see as an error result.
    """

    name: str
    title: str
    description: str
    # The input schema: an object with `properties`, `required` and no extras.
    schema: dict[str, Any]
    handler: LocalHandler
    output_schema: dict[str, Any] | None = None
    open_world: bool = False  # it reaches outside Showbug (fetches a page)

    def definition(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": self.open_world,
            },
        }
        if self.output_schema is not None:
            found["outputSchema"] = self.output_schema
        return found


LOCAL_TOOLS: dict[str, LocalTool] = {}


def register_local_tool(tool: LocalTool) -> None:
    """Add a tool to every token's tool list. Call it at import time, from a module `app/main.py` imports."""
    LOCAL_TOOLS[tool.name] = tool


def tools_of(app: FastAPI) -> dict[str, Tool]:
    """The tools, built once from the OpenAPI document: operations a token can call and an agent can use."""
    cached: dict[str, Tool] | None = getattr(app.state, "mcp_tools", None)
    if cached is None:
        doc = app.openapi()
        cached = {}
        for path, item in doc["paths"].items():
            for method, op in item.items():
                if op.get("x-mcp") is False or op.get("x-session-only"):
                    continue
                tool = _tool(path, method, op, doc)
                cached[tool.name] = tool
        app.state.mcp_tools = cached
    return cached


# --- JSON-RPC ---------------------------------------------------------------------------------------


def _json_result(data: Any, *, error: bool = False) -> dict[str, Any]:
    """Compact JSON as the text content (a client that ignores `structuredContent` still reads it)."""
    text = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    if len(text) > MAX_RESULT_CHARS:
        # Cut JSON is not JSON: say how to ask for less instead of handing over half an answer.
        text = json.dumps(
            error_body(
                413,
                "too_large",
                message=f"The answer is {len(text):,} characters, over the {MAX_RESULT_CHARS:,} a tool "
                "result may hold. Ask for less: a smaller `limit`, `fields` or `view: summary`, or page "
                "with `cursor`.",
            ),
            separators=(",", ":"),
        )
        error = True
    return {"content": [{"type": "text", "text": text}], "isError": error}


def _structured(result: dict[str, Any], data: Any, tool_has_schema: bool) -> dict[str, Any]:
    if tool_has_schema and not result["isError"] and isinstance(data, dict):
        result["structuredContent"] = data
    return result


async def _call(
    app: FastAPI,
    tool: Tool,
    args: dict[str, Any],
    actor: Actor,
    auth: str,
    base_url: str,
    seen: dict[str, str],
) -> dict[str, Any]:
    args = {name: value for name, value in args.items() if value is not None}  # a null is left out
    if bad := check_arguments(tool.schema, args):
        return _json_result(bad, error=True)
    args = {**tool.defaults, **args}
    assert actor.api_token is not None
    path = tool.path.replace("{org_id}", quote(actor.api_token.org_id, safe=""))
    for name in tool.path_args:
        path = path.replace("{" + name + "}", quote(str(args[name]), safe=""))
    headers = {"Authorization": auth}
    headers |= {header: str(args[arg]) for arg, header in tool.headers.items() if args.get(arg)}
    body = {name: args[name] for name in tool.body_args if name in args}
    # The call arrives as the caller's own request (same host and scheme), so what the route says about where
    # Showbug lives (the install snippet's URLs) is right for this caller.
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=base_url) as client:
        response = await client.request(
            tool.method,
            path,
            params={n: args[n] for n in tool.query_args if args.get(n) is not None},
            json=body if tool.has_body else None,
            headers=headers,
        )
    seen.update(
        {name: response.headers[name] for name in _RATE_HEADERS if name in response.headers}
    )
    if response.status_code == 204:
        return _json_result({"ok": True})
    try:
        data = response.json()
    except ValueError:
        return {
            "content": [{"type": "text", "text": response.text}],
            "isError": response.status_code >= 400,
        }
    result = _json_result(data, error=response.status_code >= 400)
    return _structured(result, data, tool.output_schema is not None)


async def _call_local(
    app: FastAPI, tool: LocalTool, args: dict[str, Any], actor: Actor
) -> dict[str, Any]:
    args = {name: value for name, value in args.items() if value is not None}
    if bad := check_arguments(tool.schema, args):
        return _json_result(bad, error=True)
    try:
        answer = await tool.handler(app, actor, args)
    except DomainError as error:
        return _json_result(
            error_body(
                error.status,
                error.code,
                message=error.message,
                field=error.field,
                allowed=error.allowed,
                required_scope=error.required_scope,
            ),
            error=True,
        )
    return _structured(_json_result(answer), answer, tool.output_schema is not None)


def _initialize(actor: Actor, params: dict[str, Any]) -> dict[str, Any]:
    asked = params.get("protocolVersion")
    grant = actor.api_token
    assert grant is not None
    return {
        "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "showbug", "title": "Showbug", "version": API_VERSION},
        "instructions": (
            f"Showbug records bug reports from a website's visitors (screen, voice, page replay) and sends "
            f"them to Linear, GitHub or a webhook. These tools manage organisation {grant.org_id} as "
            f"{actor.email}, limited to the token's scopes. Tools marked DESTRUCTIVE cannot be undone: "
            f"confirm with the user first. Lists are paged: pass `cursor` from `nextCursor`; `list_sessions` "
            f"returns summaries, so call `get_session` for one session's transcript. For creates, pass "
            f"`idempotencyKey` so a retry cannot make a duplicate. A secret in an answer (a webhook signing "
            f"secret, an invite link) is shown once: write it to the user's secret store before you go on. "
            f"After creating a project, `get_install_snippet` gives the code to put on the page and "
            f"`verify_install` checks that it works."
        ),
    }


async def _dispatch(
    app: FastAPI, actor: Actor, auth: str, base_url: str, seen: dict[str, str], message: Any
) -> dict[str, Any] | None:
    """The JSON-RPC answer to one message, or None when it needs none (a notification or a reply)."""
    if not isinstance(message, dict):
        return _failure(None, -32600, "Invalid Request")
    ident = message.get("id")
    method, params = message.get("method"), message.get("params") or {}
    if not isinstance(method, str):
        return (
            None
            if ("result" in message or "error" in message)
            else _failure(ident, -32600, "Invalid Request")
        )
    notification = "id" not in message
    if notification or method.startswith("notifications/"):
        return None
    if ident is not None and not isinstance(ident, _ID_TYPES):
        return _failure(None, -32600, "Invalid Request")
    try:
        if not isinstance(params, dict):
            raise RpcError(-32602, "params must be an object")
        match method:
            case "initialize":
                result: dict[str, Any] = _initialize(actor, params)
            case "ping":
                result = {}
            case "tools/list":
                assert actor.api_token is not None
                granted = actor.api_token.scopes
                result = {
                    "tools": [
                        *(t.definition() for t in tools_of(app).values() if t.offered_to(granted)),
                        *(t.definition() for t in LOCAL_TOOLS.values()),
                    ]
                }
            case "tools/call":
                name = str(params.get("name"))
                args = params.get("arguments") or {}
                if not isinstance(args, dict):
                    raise RpcError(-32602, f"Unknown tool: {params.get('name')}")
                if (local := LOCAL_TOOLS.get(name)) is not None:
                    result = await _call_local(app, local, args, actor)
                elif (tool := tools_of(app).get(name)) is not None:
                    result = await _call(app, tool, args, actor, auth, base_url, seen)
                else:
                    raise RpcError(-32602, f"Unknown tool: {params.get('name')}")
            case _:
                raise RpcError(-32601, f"Method not found: {method}")
    except RpcError as error:
        return _failure(ident, error.code, error.message)
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def _failure(ident: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


# --- HTTP -------------------------------------------------------------------------------------------


@router.post("/mcp", include_in_schema=False)
async def mcp(request: Request, services: ServicesDep) -> Response:
    auth = request.headers.get("authorization") or ""
    try:
        actor = await authenticate(services, auth)
        if actor.api_token is None:
            raise Unauthenticated()  # a dashboard session is not an MCP credential
    except Unauthenticated:
        raise Unauthenticated(headers=_CHALLENGE) from None
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_MESSAGE_BYTES:
            raise DomainError("too_large", status=413)
    try:
        message = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(_failure(None, -32700, "Parse error"), status_code=400)
    batch = isinstance(message, list)
    seen: dict[str, str] = {}  # the budget headers of the real calls this message made
    answers = [
        await _dispatch(request.app, actor, auth, str(request.base_url), seen, item)
        for item in (message if batch else [message])
    ]
    answers = [answer for answer in answers if answer is not None]
    if not answers:
        return Response(status_code=202)  # notifications and replies get no answer
    assert actor.api_token is not None
    # Every answer says how much of the token's budget is left: a call's own numbers, else where it stands now.
    budget = seen or services.token_limiter.peek(actor.api_token.id).headers()
    return JSONResponse(
        answers if batch else answers[0], headers={"Cache-Control": "no-store", **budget}
    )


@router.api_route("/mcp", methods=["GET", "DELETE"], include_in_schema=False)
async def mcp_no_stream() -> None:
    """There is no server-to-client stream and no session to end."""
    raise HTTPException(405, headers={"Allow": "POST"})
