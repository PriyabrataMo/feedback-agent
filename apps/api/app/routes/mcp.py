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
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import quote

import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from ..http import mend_surrogates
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

    @property
    def arguments(self) -> set[str]:
        return {*self.path_args, *self.query_args, *self.body_args, *self.headers}

    def offered_to(self, granted: frozenset[str]) -> bool:
        """An agent is shown only the tools its token can use, so it does not spend calls on forbidden ones."""
        return self.scope is None or token_scopes.allows(granted, self.scope)

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.annotations["title"],
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": self.annotations,
        }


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
    scope, role = op.get("x-required-scope"), op.get("x-required-role")
    text = [f"{op['summary']}."]
    if op.get("description"):
        text.append(op["description"])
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
            "readOnlyHint": method == "get",
            "destructiveHint": destructive,
            "idempotentHint": method in ("get", "delete"),
            "openWorldHint": False,
        },
        scope=scope,
    )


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


def _text_result(text: str, *, error: bool = False) -> dict[str, Any]:
    if len(text) > MAX_RESULT_CHARS:
        text = (
            text[:MAX_RESULT_CHARS]
            + "\n... truncated: ask for less with `limit`, or page with `cursor`."
        )
    return {"content": [{"type": "text", "text": text}], "isError": error}


async def _call(
    app: FastAPI, tool: Tool, args: dict[str, Any], actor: Actor, auth: str
) -> dict[str, Any]:
    unknown = sorted(set(args) - tool.arguments)
    missing = [name for name in tool.required if args.get(name) in (None, "")]
    if unknown or missing:
        problem = (f"Unknown argument(s): {', '.join(unknown)}. " if unknown else "") + (
            f"Missing required argument(s): {', '.join(missing)}." if missing else ""
        )
        return _text_result(problem.strip(), error=True)
    assert actor.api_token is not None
    path = tool.path.replace("{org_id}", quote(actor.api_token.org_id, safe=""))
    for name in tool.path_args:
        path = path.replace("{" + name + "}", quote(str(args[name]), safe=""))
    headers = {"Authorization": auth}
    headers |= {header: str(args[arg]) for arg, header in tool.headers.items() if args.get(arg)}
    body = {name: args[name] for name in tool.body_args if name in args}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://showbug.internal") as client:
        response = await client.request(
            tool.method,
            path,
            params={n: args[n] for n in tool.query_args if args.get(n) is not None},
            json=body if tool.has_body else None,
            headers=headers,
        )
    if response.status_code == 204:
        return _text_result('{"ok": true}')
    try:
        text = json.dumps(response.json(), indent=2)
    except ValueError:
        text = response.text
    return _text_result(text, error=response.status_code >= 400)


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
            f"confirm with the user first. Lists are paged: pass `cursor` from `nextCursor`. For creates, "
            f"pass `idempotencyKey` so a retry cannot make a duplicate."
        ),
    }


async def _dispatch(app: FastAPI, actor: Actor, auth: str, message: Any) -> dict[str, Any] | None:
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
                        t.definition() for t in tools_of(app).values() if t.offered_to(granted)
                    ]
                }
            case "tools/call":
                tool = tools_of(app).get(str(params.get("name")))
                args = params.get("arguments") or {}
                if tool is None or not isinstance(args, dict):
                    raise RpcError(-32602, f"Unknown tool: {params.get('name')}")
                result = await _call(app, tool, args, actor, auth)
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
        message = mend_surrogates(json.loads(raw))  # an id or an argument is echoed or stored
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(_failure(None, -32700, "Parse error"), status_code=400)
    batch = isinstance(message, list)
    answers = [
        await _dispatch(request.app, actor, auth, item)
        for item in (message if batch else [message])
    ]
    answers = [answer for answer in answers if answer is not None]
    if not answers:
        return Response(status_code=202)  # notifications and replies get no answer
    return JSONResponse(answers if batch else answers[0], headers={"Cache-Control": "no-store"})


@router.api_route("/mcp", methods=["GET", "DELETE"], include_in_schema=False)
async def mcp_no_stream() -> None:
    """There is no server-to-client stream and no session to end."""
    raise HTTPException(405, headers={"Allow": "POST"})
