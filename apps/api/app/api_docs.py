"""
How a route declares its OpenAPI operation: `@router.post(path, **op("createProject", "Create a project", ...))`.

The operation id is the contract (it names the CLI command and the MCP tool, and never changes once published);
the summary and description are for people and for the agents that read the MCP tool list. Which scope and role a
route needs is not repeated here: it is read from the route's `access` parameter (routes/deps.py).
"""

from typing import Any

from pydantic import BaseModel

Tag = str
ACCOUNT: Tag = "Account"
ORGANISATION: Tag = "Organisation"
MEMBERS: Tag = "Members"
INVITES: Tag = "Invites"
AUDIT: Tag = "Audit log"
TOKENS: Tag = "API tokens"
PROJECTS: Tag = "Projects"
ORIGINS: Tag = "Allowed origins"
KEYS: Tag = "SDK keys"
INTEGRATIONS: Tag = "Integrations"
DELIVERIES: Tag = "Deliveries"
SESSIONS: Tag = "Sessions"
VIEWS: Tag = "Saved views"
COMMENTS: Tag = "Comments"
INSIGHTS: Tag = "Insights"
NOTIFICATIONS: Tag = "Notifications"
USAGE: Tag = "Usage"

TAGS: list[dict[str, str]] = [
    {"name": ACCOUNT, "description": "Who the credential is."},
    {"name": ORGANISATION, "description": "The organisation the credential belongs to."},
    {"name": MEMBERS, "description": "People in the organisation and their roles."},
    {"name": INVITES, "description": "Invitations to join the organisation."},
    {"name": AUDIT, "description": "Who changed what, newest first."},
    {"name": TOKENS, "description": "API tokens. Managed by signed-in owners and admins only."},
    {"name": PROJECTS, "description": "A project is one website or app that embeds the widget."},
    {"name": ORIGINS, "description": "The pages allowed to use a project's keys."},
    {"name": KEYS, "description": "Public keys that go in the widget's script tag."},
    {
        "name": INTEGRATIONS,
        "description": "Where reports go: Linear, GitHub, Slack or your webhook.",
    },
    {"name": DELIVERIES, "description": "The log of what was sent to integrations."},
    {"name": SESSIONS, "description": "Recorded sessions and the tickets made from them."},
    {"name": VIEWS, "description": "Named filters over the sessions list, personal or shared."},
    {"name": COMMENTS, "description": "What the team says about a session, pinned to a moment."},
    {"name": INSIGHTS, "description": "Trends and the environments reports came from."},
    {"name": NOTIFICATIONS, "description": "Which emails you get from the organisation."},
    {"name": USAGE, "description": "The plan and how much of it this period has used."},
]


def op(
    operation_id: str,
    summary: str,
    *,
    tag: Tag,
    ok: Any = None,
    status: int = 200,
    body: type[BaseModel] | None = None,
    description: str | None = None,
    destructive: bool = False,
    mcp: bool = True,
    binary: str | None = None,
) -> dict[str, Any]:
    """
    Keyword arguments for a FastAPI route decorator. `ok` (a model, or any type such as a list) and `body`
    only describe: the route keeps returning dicts and validating by hand. `destructive` marks what cannot
    be undone (DELETE always is); `mcp=False` keeps a route out of the MCP tool list (binary or very large
    answers); `binary` is the media type of an answer that is a file.
    """
    extra: dict[str, Any] = {}
    if body is not None:
        extra["requestBody"] = {
            "required": True,
            "content": {
                "application/json": {"schema": {"$ref": f"#/components/schemas/{body.__name__}"}}
            },
        }
    if destructive:
        extra["x-destructive"] = True
    if not mcp:
        extra["x-mcp"] = False
    kwargs: dict[str, Any] = {
        "operation_id": operation_id,
        "summary": summary,
        "description": description,
        "tags": [tag],
        "status_code": status,
        "openapi_extra": extra or None,
    }
    if ok is not None:
        kwargs["responses"] = {status: {"model": ok}}
    if binary is not None:
        kwargs["responses"] = {
            status: {
                "description": "The file's bytes. Supports byte ranges (`Range`).",
                "content": {binary: {"schema": {"type": "string", "format": "binary"}}},
            }
        }
    return kwargs
