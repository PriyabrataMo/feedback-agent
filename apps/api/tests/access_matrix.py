"""
The access-control matrix: every route of the API, and what each kind of caller gets from it.

This file is the policy, written out on its own and not read from the routes. tests/test_access_matrix.py sends
every cell to the real app and fails when an answer differs, and when the app has a route that is not listed here.
docs/access-control.md is this file rendered:

    cd apps/api && uv run python tests/access_matrix.py > ../../docs/access-control.md

A test keeps the two the same, so a change to who may do what is made here, shows in the document's diff, and is then
either matched by the code or refused by the tests.

Two kinds of row:

  OrgRoute   a route under /api/v1/orgs/{org_id}. It names the least role that gets the thing done and the scope an
             API token needs; `expected` works every caller's answer out from those two (and from `gate`, `inner` and
             `token` where a rule inside the route asks for more than the route's own gate).
  Route      everything else (sign-in, invite links, the device login, the widget's routes, the public demo, MCP).
             Its callers have nothing in common, so each case says who is calling and what they get.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

ROLES: Final = ("viewer", "member", "admin", "owner")
NOBODY: Final = (
    "nobody"  # only the thing's own author or owner, who is never the caller in that row
)
_RANK: Final = {role: rank for rank, role in enumerate((*ROLES, NOBODY))}

# Who calls an organisation's route. The first four are people signed in at the dashboard, members of the org.
PEOPLE: Final = ("owner", "admin", "member", "viewer")
LEVELS: Final = (
    *PEOPLE,
    "outsider",  # signed in, but not a member of this org
    "signed-out",  # no credential
    "expired-session",  # a dashboard session past its seven days
    "suspended-org",  # the owner, signed in, of an organisation an operator suspended
    "deleting-org",  # the owner, signed in, after asking for the organisation to be deleted
    "token",  # an API token an admin made, holding every scope
    "token-of-owner",  # every scope, made by an owner: still never more than an admin
    "token-no-scope",  # an admin's token holding every scope but this resource's
    "token-read-only",  # an admin's token holding every `:read` scope and no `:write`
    "token-of-viewer",  # every scope, but the person who made it is a viewer now
    "token-other-org",  # another organisation's token, with every scope
    "token-revoked",
    "token-expired",
)
LEVEL_TITLES: Final = {
    "owner": "Owner",
    "admin": "Admin",
    "member": "Member",
    "viewer": "Viewer",
    "outsider": "Not a member",
    "signed-out": "Signed out",
    "expired-session": "Expired session",
    "suspended-org": "Suspended org",
    "deleting-org": "Org being deleted",
    "token": "Token",
    "token-of-owner": "Owner's token",
    "token-no-scope": "Token, no scope",
    "token-read-only": "Token, read-only",
    "token-of-viewer": "Viewer's token",
    "token-other-org": "Other org's token",
    "token-revoked": "Revoked token",
    "token-expired": "Expired token",
}


@dataclass(frozen=True, slots=True)
class Cell:
    """One answer: the status and, for a refusal, the error code."""

    status: int
    code: str | None = None

    @property
    def allowed(self) -> bool:
        return self.status < 400

    def __str__(self) -> str:
        return str(self.status) if self.code is None else f"{self.status} `{self.code}`"


FORBIDDEN: Final = Cell(403, "forbidden")
OWNER_ONLY: Final = Cell(403, "owner_required")
VIEW_OWNER_ONLY: Final = Cell(403, "view_owner_only")
SESSION_ONLY: Final = Cell(403, "session_required")
NO_SCOPE: Final = Cell(403, "insufficient_scope")
NOT_FOUND: Final = Cell(404, "not_found")
SIGNED_OUT: Final = Cell(401, "unauthenticated")
SUSPENDED: Final = Cell(403, "org_suspended")

Seeded = Any  # tests/test_access_matrix.py `Seeded`: the ids a request names
Maker = Mapping[str, Any] | Callable[[Seeded], Mapping[str, Any]] | None

ORG: Final = "/api/v1/orgs/{org_id}"


@dataclass(frozen=True, slots=True)
class OrgRoute:
    area: str
    method: str
    path: str  # after /api/v1/orgs/{org_id}
    what: str
    role: str  # the least role that gets it done
    scope: str | None  # what an API token must hold; None: signed-in people only, never a token
    ok: int = 200
    # A rule inside the route can ask for more than the route's own gate. `gate` is what the route asks for,
    # and `inner` what someone gets who passes the gate but not the rule.
    gate: str | None = None
    inner: Cell = FORBIDDEN
    # What an admin's token holding the scope gets, where that is not what an admin gets.
    token: Cell | None = None
    body: Maker = None
    query: Maker = None
    # Which seeded thing a path parameter names, where it is not the usual one (`Seeded.thing`).
    fill: Mapping[str, str] = field(default_factory=dict)
    # A caller whose answer follows none of the above.
    odd: Mapping[str, Cell] = field(default_factory=dict)
    case: str = ""  # tells apart the rows of a route that has more than one
    note: str = ""

    @property
    def full_path(self) -> str:
        return ORG + self.path

    @property
    def id(self) -> str:
        return f"{self.method} {self.path or '/'}" + (f" ({self.case})" if self.case else "")


def expected(route: OrgRoute, level: str) -> Cell:
    """What `level` gets from `route`. The order of the refusals is the order the API checks in."""
    done = Cell(route.ok)
    gate = route.gate or route.role

    def as_role(role: str) -> Cell:
        if _RANK[role] < _RANK[gate]:
            return FORBIDDEN
        return done if _RANK[role] >= _RANK[route.role] else route.inner

    if level in route.odd:
        return route.odd[level]
    if level in PEOPLE:
        return as_role(level)
    if level in ("outsider", "deleting-org"):
        return NOT_FOUND  # the same answer as an organisation that does not exist
    if level == "suspended-org":
        return SUSPENDED  # nothing is read or changed until an operator lifts it
    if level in ("signed-out", "expired-session", "token-revoked", "token-expired"):
        return SIGNED_OUT
    if route.scope is None:
        return SESSION_ONLY
    if level == "token-other-org":
        return NOT_FOUND
    if level == "token-no-scope":
        return NO_SCOPE
    if level == "token-read-only" and not route.scope.endswith(":read"):
        return NO_SCOPE
    if level == "token-of-viewer":
        return as_role("viewer")  # a token is worth what its maker is worth today
    answer = as_role("admin")  # and never more than an admin, whoever made it
    return route.token if route.token is not None and answer == done else answer


# --- the organisation's routes ----------------------------------------------------------------------

ORGS = "Organisation"
MEMBERS = "Members and invites"
PROJECTS = "Projects and SDK keys"
SESSIONS = "Sessions and media"
TRIAGE = "Triage, saved views and comments"
INTEGRATIONS = "Destinations and connections"
NOTIFICATIONS = "Notifications"
AUDIT = "Audit log"
INSIGHTS = "Insights"
TOKENS = "API tokens"
SETTINGS = "Retention and deleting the organisation"

_P = "/projects/{project_id}"
_I = _P + "/integrations"
_S = "/sessions/{session_id}"
_C = _S + "/comments"

ORG_ROUTES: Final[tuple[OrgRoute, ...]] = (
    # --- organisation
    OrgRoute(ORGS, "GET", "", "Read the organisation", "viewer", "org:read"),
    OrgRoute(ORGS, "PATCH", "", "Rename it", "admin", "org:write", body={"name": "Alpha, renamed"}),
    # --- members and invites
    OrgRoute(
        MEMBERS,
        "GET",
        "/members",
        "List members",
        "viewer",
        "members:read",
        note="Names, emails and roles of members only.",
    ),
    OrgRoute(
        MEMBERS,
        "PATCH",
        "/members/{user_id}",
        "Change a member's role",
        "admin",
        "members:write",
        body={"role": "viewer"},
        case="a non-owner, to a non-owner role",
    ),
    OrgRoute(
        MEMBERS,
        "PATCH",
        "/members/{user_id}",
        "Make someone an owner",
        "owner",
        "members:write",
        gate="admin",
        inner=OWNER_ONLY,
        body={"role": "owner"},
        case="to owner",
        note="A token never touches owners, whoever made it.",
    ),
    OrgRoute(
        MEMBERS,
        "PATCH",
        "/members/{user_id}",
        "Change an owner's role",
        "owner",
        "members:write",
        gate="admin",
        inner=OWNER_ONLY,
        body={"role": "admin"},
        fill={"user_id": "co_owner"},
        case="an owner",
    ),
    OrgRoute(
        MEMBERS,
        "DELETE",
        "/members/{user_id}",
        "Remove someone else",
        "admin",
        "members:write",
        ok=204,
        gate="viewer",
        case="someone else",
    ),
    OrgRoute(
        MEMBERS,
        "DELETE",
        "/members/{user_id}",
        "Remove an owner",
        "owner",
        "members:write",
        ok=204,
        gate="admin",
        inner=OWNER_ONLY,
        fill={"user_id": "co_owner"},
        case="an owner",
    ),
    OrgRoute(
        MEMBERS,
        "DELETE",
        "/members/{user_id}",
        "Leave the organisation",
        "viewer",
        "members:write",
        ok=204,
        fill={"user_id": "self"},
        odd={"token-of-owner": OWNER_ONLY},
        case="yourself",
        note="The last owner cannot leave (409 `last_owner`). A token removes the person who made it, "
        "unless that person is an owner: a token never touches an owner.",
    ),
    OrgRoute(
        MEMBERS,
        "GET",
        "/invites",
        "List pending invites",
        "admin",
        "members:read",
        note="Invited addresses are not members yet, so only admins read them.",
    ),
    OrgRoute(
        MEMBERS,
        "POST",
        "/invites",
        "Invite someone",
        "admin",
        "members:write",
        ok=201,
        body={"email": "fresh@alpha.example", "role": "member"},
        case="as a non-owner",
        note="The link is in this answer once.",
    ),
    OrgRoute(
        MEMBERS,
        "POST",
        "/invites",
        "Invite an owner",
        "owner",
        "members:write",
        ok=201,
        gate="admin",
        inner=OWNER_ONLY,
        body={"email": "fresh@alpha.example", "role": "owner"},
        case="as an owner",
    ),
    OrgRoute(
        MEMBERS,
        "POST",
        "/invites/{invite_id}/resend",
        "Email an invite again",
        "admin",
        "members:write",
        ok=201,
        case="a non-owner invite",
    ),
    OrgRoute(
        MEMBERS,
        "POST",
        "/invites/{invite_id}/resend",
        "Email an owner's invite again",
        "owner",
        "members:write",
        ok=201,
        gate="admin",
        inner=OWNER_ONLY,
        fill={"invite_id": "owner_invite"},
        case="an owner invite",
    ),
    OrgRoute(
        MEMBERS,
        "POST",
        "/invites/{invite_id}/link",
        "Make a new invite link",
        "admin",
        None,
        ok=201,
        case="a non-owner invite",
        note="A link is a credential shown on screen: never to a token.",
    ),
    OrgRoute(
        MEMBERS,
        "POST",
        "/invites/{invite_id}/link",
        "Make a new link for an owner's invite",
        "owner",
        None,
        ok=201,
        gate="admin",
        inner=OWNER_ONLY,
        fill={"invite_id": "owner_invite"},
        case="an owner invite",
    ),
    OrgRoute(
        MEMBERS,
        "DELETE",
        "/invites/{invite_id}",
        "Revoke an invite",
        "admin",
        "members:write",
        ok=204,
        case="a non-owner invite",
    ),
    OrgRoute(
        MEMBERS,
        "DELETE",
        "/invites/{invite_id}",
        "Revoke an owner's invite",
        "admin",
        "members:write",
        ok=204,
        fill={"invite_id": "owner_invite"},
        case="an owner invite",
        note="Taking an invite away gives nobody anything, so an admin may.",
    ),
    # --- audit
    OrgRoute(AUDIT, "GET", "/audit", "Read the audit log", "admin", "audit:read"),
    # --- projects and keys
    OrgRoute(PROJECTS, "GET", "/projects", "List projects", "viewer", "projects:read"),
    OrgRoute(
        PROJECTS,
        "POST",
        "/projects",
        "Create a project",
        "admin",
        "projects:write",
        ok=201,
        body={"name": "Checkout", "allowedOrigins": ["https://checkout.alpha.example"]},
    ),
    OrgRoute(PROJECTS, "GET", _P, "Read a project and its keys", "viewer", "projects:read"),
    OrgRoute(
        PROJECTS,
        "PATCH",
        _P,
        "Change a project (name, origins, limits, status)",
        "admin",
        "projects:write",
        body={"name": "Renamed project"},
    ),
    OrgRoute(PROJECTS, "GET", _P + "/origins", "List allowed origins", "viewer", "projects:read"),
    OrgRoute(
        PROJECTS,
        "POST",
        _P + "/origins",
        "Allow an origin",
        "admin",
        "projects:write",
        body={"origin": "https://new.alpha.example"},
    ),
    OrgRoute(
        PROJECTS,
        "DELETE",
        _P + "/origins",
        "Stop allowing an origin",
        "admin",
        "projects:write",
        query=lambda s: {"origin": s.origin},
    ),
    OrgRoute(
        PROJECTS,
        "GET",
        _P + "/keys",
        "List SDK keys",
        "viewer",
        "keys:read",
        note="A public key is not a secret: it ships in the customer's page.",
    ),
    OrgRoute(PROJECTS, "GET", _P + "/install", "Get the install snippet", "viewer", "keys:read"),
    OrgRoute(
        PROJECTS,
        "POST",
        _P + "/keys",
        "Create an SDK key",
        "admin",
        "keys:write",
        ok=201,
        body={"label": "second"},
    ),
    OrgRoute(PROJECTS, "DELETE", _P + "/keys/{key_id}", "Revoke an SDK key", "admin", "keys:write"),
    # --- sessions and media
    OrgRoute(
        SESSIONS,
        "GET",
        "/sessions",
        "List sessions",
        "viewer",
        "sessions:read",
        note="Transcripts, summaries and the reporter's id are in the list.",
    ),
    OrgRoute(
        SESSIONS, "GET", "/sessions/counts", "Count what needs triage", "viewer", "sessions:read"
    ),
    OrgRoute(SESSIONS, "GET", _S, "Read a session", "viewer", "sessions:read"),
    OrgRoute(SESSIONS, "GET", _S + "/events", "Read the page replay", "viewer", "sessions:read"),
    OrgRoute(SESSIONS, "GET", _S + "/media", "Download the recording", "viewer", "sessions:read"),
    OrgRoute(
        SESSIONS,
        "POST",
        _S + "/ticket/retry",
        "Send a session to its integrations again",
        "admin",
        "integrations:write",
    ),
    OrgRoute(
        SESSIONS,
        "DELETE",
        _S,
        "Delete a session and its recording",
        "admin",
        None,
        ok=204,
        note="Erasing a recording has no scope, so no token can.",
    ),
    # --- triage, saved views and comments
    OrgRoute(
        TRIAGE,
        "PATCH",
        _S,
        "Triage a session (state, assignee, priority)",
        "member",
        "sessions:write",
        body={"triage": "triaged"},
    ),
    OrgRoute(
        TRIAGE,
        "POST",
        "/sessions/bulk",
        "Triage several sessions",
        "member",
        "sessions:write",
        body=lambda s: {"ids": [s.session_id], "triage": "triaged"},
    ),
    OrgRoute(
        TRIAGE,
        "GET",
        "/views",
        "List saved views",
        "viewer",
        "sessions:read",
        note="The caller's own and the shared ones. Never another person's personal view.",
    ),
    OrgRoute(
        TRIAGE,
        "POST",
        "/views",
        "Save a view",
        "member",
        "sessions:write",
        ok=201,
        body={"name": "Open and urgent", "filter": {"triage": "open"}, "shared": True},
    ),
    OrgRoute(
        TRIAGE,
        "PATCH",
        "/views/{view_id}",
        "Change your own view",
        "member",
        "sessions:write",
        body={"name": "Renamed view"},
        case="your own",
    ),
    OrgRoute(
        TRIAGE,
        "PATCH",
        "/views/{view_id}",
        "Rename someone else's shared view",
        NOBODY,
        "sessions:write",
        gate="member",
        inner=VIEW_OWNER_ONLY,
        body={"name": "Taken over"},
        fill={"view_id": "others_shared_view"},
        case="someone else's shared view, rename",
    ),
    OrgRoute(
        TRIAGE,
        "PATCH",
        "/views/{view_id}",
        "Take someone else's view off the shared list",
        "admin",
        "sessions:write",
        gate="member",
        inner=VIEW_OWNER_ONLY,
        body={"shared": False},
        fill={"view_id": "others_shared_view"},
        case="someone else's shared view, unshare",
    ),
    OrgRoute(
        TRIAGE,
        "PATCH",
        "/views/{view_id}",
        "Change someone else's personal view",
        NOBODY,
        "sessions:write",
        gate="member",
        inner=NOT_FOUND,
        body={"name": "Taken over"},
        fill={"view_id": "others_personal_view"},
        case="someone else's personal view",
        note="It does not exist for anyone but its owner.",
    ),
    OrgRoute(
        TRIAGE,
        "DELETE",
        "/views/{view_id}",
        "Delete your own view",
        "member",
        "sessions:write",
        ok=204,
        case="your own",
    ),
    OrgRoute(
        TRIAGE,
        "DELETE",
        "/views/{view_id}",
        "Delete someone else's shared view",
        "admin",
        "sessions:write",
        ok=204,
        gate="member",
        inner=VIEW_OWNER_ONLY,
        fill={"view_id": "others_shared_view"},
        case="someone else's shared view",
    ),
    OrgRoute(
        TRIAGE,
        "DELETE",
        "/views/{view_id}",
        "Delete someone else's personal view",
        NOBODY,
        "sessions:write",
        ok=204,
        gate="member",
        inner=NOT_FOUND,
        fill={"view_id": "others_personal_view"},
        case="someone else's personal view",
    ),
    OrgRoute(
        TRIAGE,
        "GET",
        _C,
        "Read a session's comments",
        "viewer",
        "comments:read",
        note="With each author's and mentioned member's name and email.",
    ),
    OrgRoute(
        TRIAGE,
        "POST",
        _C,
        "Comment on a session",
        "member",
        "comments:write",
        ok=201,
        body=lambda s: {"body": "Reproduced on staging", "mentions": [s.target_id]},
    ),
    OrgRoute(
        TRIAGE,
        "PATCH",
        _C + "/{comment_id}",
        "Edit your own comment",
        "member",
        "comments:write",
        body={"body": "Edited"},
        case="your own",
    ),
    OrgRoute(
        TRIAGE,
        "PATCH",
        _C + "/{comment_id}",
        "Edit someone else's comment",
        NOBODY,
        "comments:write",
        gate="member",
        body={"body": "Words put in a mouth"},
        fill={"comment_id": "others_comment"},
        case="someone else's",
    ),
    OrgRoute(
        TRIAGE,
        "DELETE",
        _C + "/{comment_id}",
        "Delete your own comment",
        "member",
        "comments:write",
        ok=204,
        case="your own",
    ),
    OrgRoute(
        TRIAGE,
        "DELETE",
        _C + "/{comment_id}",
        "Delete someone else's comment",
        "admin",
        "comments:write",
        ok=204,
        gate="member",
        token=FORBIDDEN,
        fill={"comment_id": "others_comment"},
        case="someone else's",
        note="An admin at a browser may; a token never deletes another person's words.",
    ),
    # --- destinations and connections
    OrgRoute(
        INTEGRATIONS,
        "GET",
        _I,
        "List a project's integrations",
        "viewer",
        "integrations:read",
        note="A webhook's address is shown; signing secrets, keys and Slack URLs never.",
    ),
    OrgRoute(
        INTEGRATIONS,
        "GET",
        _I + "/deliveries",
        "Read the delivery log",
        "viewer",
        "integrations:read",
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        _I + "/deliveries/{delivery_id}/retry",
        "Retry a delivery",
        "admin",
        "integrations:write",
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        _I,
        "Send reports to Linear or GitHub",
        "admin",
        "integrations:write",
        ok=201,
        body=lambda s: {
            "kind": "linear",
            "connectionId": s.connection_id,
            "teamId": "team-2",
            "teamName": "Second team",
        },
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        _I + "/webhook",
        "Create a webhook",
        "admin",
        "integrations:write",
        ok=201,
        body={"url": "https://hooks.alpha.example/second", "events": ["session.completed"]},
        note="The signing secret is in this answer once.",
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        _I + "/slack",
        "Post reports to Slack",
        "admin",
        "integrations:write",
        ok=201,
        body={"url": "https://hooks.slack.com/services/T000/B000/XXXX"},
    ),
    OrgRoute(
        INTEGRATIONS,
        "PATCH",
        _I + "/{destination_id}",
        "Change, pause or resume an integration",
        "admin",
        "integrations:write",
        body={"status": "paused"},
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        _I + "/{destination_id}/test",
        "Test an integration",
        "admin",
        "integrations:write",
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        _I + "/{destination_id}/test-issue",
        "Open a test issue",
        "admin",
        "integrations:write",
        fill={"destination_id": "linear"},
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        _I + "/{destination_id}/rotate-secret",
        "Rotate a webhook's signing secret",
        "admin",
        "integrations:write",
        note="The new secret is in this answer once.",
    ),
    OrgRoute(
        INTEGRATIONS,
        "DELETE",
        _I + "/{destination_id}",
        "Remove an integration",
        "admin",
        "integrations:write",
        ok=204,
    ),
    OrgRoute(
        INTEGRATIONS,
        "GET",
        "/connections",
        "List the organisation's connections",
        "viewer",
        "integrations:read",
        note="Who each is connected as. Never a credential.",
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        "/connections/linear/api-key",
        "Connect Linear with an API key",
        "admin",
        "integrations:write",
        ok=201,
        body={"apiKey": "lin_api_" + "k" * 40},
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        "/connections/github/pat",
        "Connect GitHub with a token",
        "admin",
        "integrations:write",
        ok=201,
        body={"token": "ghp_" + "t" * 36},
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        "/connections/{provider}/oauth",
        "Start connecting in a browser",
        "admin",
        "integrations:write",
        body=lambda s: {"projectId": s.project_id},
    ),
    OrgRoute(
        INTEGRATIONS,
        "GET",
        "/connections/{connection_id}/options",
        "List a connection's teams or repositories",
        "admin",
        "integrations:read",
        note="Read live from the provider with the stored credential, so admins only.",
    ),
    OrgRoute(
        INTEGRATIONS,
        "POST",
        "/connections/{connection_id}/test",
        "Test a connection",
        "admin",
        "integrations:write",
    ),
    OrgRoute(
        INTEGRATIONS,
        "DELETE",
        "/connections/{connection_id}",
        "Disconnect Linear or GitHub",
        "admin",
        "integrations:write",
        ok=204,
    ),
    # --- notifications
    OrgRoute(
        NOTIFICATIONS,
        "GET",
        "/notifications/preferences",
        "Read your own email preferences",
        "viewer",
        "notifications:read",
        note="Only the caller's own.",
    ),
    OrgRoute(
        NOTIFICATIONS,
        "PUT",
        "/notifications/preferences",
        "Change your own email preferences",
        "viewer",
        "notifications:write",
        body={"newReport": True},
    ),
    # --- insights
    OrgRoute(
        INSIGHTS,
        "GET",
        "/stats",
        "Read the trends",
        "viewer",
        "sessions:read",
        note="`delivery` is null for a token without `integrations:read`.",
    ),
    OrgRoute(
        INSIGHTS,
        "GET",
        "/sessions/facets",
        "Count sessions by environment",
        "viewer",
        "sessions:read",
    ),
    # --- API tokens
    OrgRoute(
        TOKENS,
        "GET",
        "/tokens",
        "List API tokens",
        "admin",
        None,
        note="Name, scopes and the last four characters. Never the secret.",
    ),
    OrgRoute(
        TOKENS,
        "POST",
        "/tokens",
        "Create an API token",
        "admin",
        None,
        ok=201,
        body={"name": "Deploy bot", "scopes": ["projects:read"]},
        note="The secret is in this answer once. A token can never make a token.",
    ),
    OrgRoute(TOKENS, "DELETE", "/tokens/{token_id}", "Revoke an API token", "admin", None),
    # --- retention, and deleting the organisation
    OrgRoute(SETTINGS, "GET", "/retention", "Read the data retention", "admin", None),
    OrgRoute(
        SETTINGS,
        "PUT",
        "/retention",
        "Choose the data retention",
        "owner",
        None,
        body={"days": 30},
    ),
    OrgRoute(
        SETTINGS,
        "DELETE",
        "",
        "Delete the organisation",
        "owner",
        None,
        ok=202,
        body=lambda s: {"confirm": s.org_slug},
    ),
)

AREAS: Final = (
    ORGS,
    MEMBERS,
    PROJECTS,
    SESSIONS,
    TRIAGE,
    INTEGRATIONS,
    NOTIFICATIONS,
    AUDIT,
    INSIGHTS,
    TOKENS,
    SETTINGS,
)

# --- every other route ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Case:
    who: str  # the caller, in words
    expect: Cell
    send: str  # the function in tests/test_access_matrix.py that plays this caller


@dataclass(frozen=True, slots=True)
class Route:
    area: str
    method: str
    path: str  # as the app has it
    what: str
    cases: tuple[Case, ...]
    note: str = ""


def _case(who: str, status: int, code: str | None, send: str) -> Case:
    return Case(who, Cell(status, code), send)


HEALTH = "Health and the API's own description"
SIGN_IN = "Sign-in and account"
INVITE_LINKS = "Invite links"
DEVICE = "Browser sign-in for the CLI (device login)"
CALLBACKS = "Integration callbacks"
MCP = "MCP"
WIDGET = "Widget (public key and Origin)"
DEMO = "Public demo"
STORAGE = "Development storage"

_SDK_COMMON = (
    _case("A page on another origin", 403, "origin_not_allowed", "sdk_wrong_origin"),
    _case("No Origin header (a script)", 403, "origin_not_allowed", "sdk_no_origin"),
    _case("A revoked key", 401, "invalid_key", "sdk_revoked_key"),
)


def _session_cases(done: int, name: str) -> tuple[Case, ...]:
    return (
        _case("The session's own project key, from its origin", done, None, f"{name}_own"),
        _case("Another organisation's key and origin", 404, "not_found", f"{name}_other_org"),
        _case("Another project's key in the same org", 404, "not_found", f"{name}_other_project"),
        *(Case(c.who, c.expect, f"{name}_{c.send.removeprefix('sdk_')}") for c in _SDK_COMMON),
    )


ROUTES: Final[tuple[Route, ...]] = (
    Route(HEALTH, "GET", "/healthz", "Liveness", (_case("Anyone", 200, None, "healthz"),)),
    Route(
        HEALTH,
        "GET",
        "/readyz",
        "Readiness, with queue counts",
        (_case("Anyone", 200, None, "readyz"),),
        note="Counts of queued work across all organisations; no names, ids or content.",
    ),
    Route(
        HEALTH,
        "GET",
        "/api/v1/openapi.json",
        "The machine API's description",
        (_case("Anyone", 200, None, "openapi"),),
    ),
    Route(
        SIGN_IN,
        "GET",
        "/api/v1/auth/methods",
        "Which sign-in methods are on",
        (_case("Anyone", 200, None, "auth_methods"),),
    ),
    Route(
        SIGN_IN,
        "POST",
        "/api/v1/auth/google",
        "Sign in with Google",
        (
            _case("Anyone, Google not configured", 503, "google_not_configured", "google_off"),
            _case("A token Google did not sign", 401, "invalid_google_token", "google_bad"),
        ),
    ),
    Route(
        SIGN_IN,
        "POST",
        "/api/v1/auth/dev",
        "Sign in as any address (development only)",
        (
            _case("Anyone, outside production", 200, None, "dev_sign_in"),
            _case("Anyone, in production", 404, "not_found", "dev_sign_in_production"),
        ),
    ),
    Route(
        SIGN_IN,
        "POST",
        "/api/v1/auth/demo",
        "The single demo account",
        (
            _case("Anyone, demo sign-in not configured", 404, "not_found", "demo_login_off"),
            _case("A wrong password", 401, "invalid_credentials", "demo_login_wrong"),
            _case("The demo account's password", 200, None, "demo_login_right"),
        ),
    ),
    Route(
        SIGN_IN,
        "POST",
        "/api/v1/auth/logout",
        "Sign out",
        (
            _case("Signed in", 204, None, "logout"),
            _case("Signed out", 401, "unauthenticated", "logout_signed_out"),
            _case("An API token", 403, "session_required", "logout_token"),
        ),
        note="Ends the session it is called with, nothing else.",
    ),
    Route(
        SIGN_IN,
        "GET",
        "/api/v1/me",
        "Who the credential is",
        (
            _case("Signed in", 200, None, "me"),
            _case("An API token", 200, None, "me_token"),
            _case("Signed out", 401, "unauthenticated", "me_signed_out"),
            _case("An expired session", 401, "unauthenticated", "me_expired"),
            _case("A revoked token", 401, "unauthenticated", "me_revoked"),
            _case("A disabled account", 401, "unauthenticated", "me_disabled"),
        ),
        note="A person sees only their own organisations; a token only its one.",
    ),
    Route(
        SIGN_IN,
        "POST",
        "/api/v1/orgs",
        "Create an organisation",
        (
            _case("Signed in", 201, None, "create_org"),
            _case("Signed out", 401, "unauthenticated", "create_org_signed_out"),
            _case("An API token", 403, "session_required", "create_org_token"),
        ),
    ),
    Route(
        INVITE_LINKS,
        "GET",
        "/api/v1/invites/{token}",
        "What an invite link offers",
        (
            _case("Anyone holding the link", 200, None, "invite_preview"),
            _case("A link nobody made", 404, "not_found", "invite_preview_unknown"),
            _case("An expired link", 404, "not_found", "invite_preview_expired"),
            _case("A revoked link", 404, "not_found", "invite_preview_revoked"),
            _case("A link that was already used", 404, "not_found", "invite_preview_used"),
        ),
        note="Shows the organisation's name, the invited address and the role. The link is the credential.",
    ),
    Route(
        INVITE_LINKS,
        "POST",
        "/api/v1/invites/{token}/accept",
        "Join the organisation",
        (
            _case("The invited address, signed in", 200, None, "invite_accept"),
            _case("Signed out", 401, "unauthenticated", "invite_accept_signed_out"),
            _case("Someone else, signed in", 403, "invite_email_mismatch", "invite_accept_wrong"),
            _case("An API token", 403, "session_required", "invite_accept_token"),
            _case("An expired link", 404, "not_found", "invite_accept_expired"),
            _case("A revoked link", 404, "not_found", "invite_accept_revoked"),
            _case("A link that was already used", 404, "not_found", "invite_accept_used"),
        ),
    ),
    Route(
        DEVICE,
        "POST",
        "/api/v1/device/code",
        "A terminal asks to sign in",
        (_case("Anyone", 200, None, "device_start"),),
        note="Limited per address. Gives nothing until a signed-in admin approves.",
    ),
    Route(
        DEVICE,
        "POST",
        "/api/v1/device/token",
        "The terminal collects its token",
        (
            _case("The device code, once approved", 200, None, "device_collect"),
            _case("The device code, not yet approved", 400, "authorization_pending", "device_wait"),
            _case(
                "The same code a second time", 400, "invalid_device_code", "device_collect_twice"
            ),
            _case("A code nobody was given", 400, "invalid_device_code", "device_unknown"),
            _case("A denied request", 400, "access_denied", "device_denied"),
        ),
    ),
    Route(
        DEVICE,
        "GET",
        "/api/v1/device/requests/{user_code}",
        "What a terminal is asking for",
        (
            _case("Signed in", 200, None, "device_describe"),
            _case("Signed out", 401, "unauthenticated", "device_describe_signed_out"),
            _case("An API token", 403, "session_required", "device_describe_token"),
            _case("A code nobody was given", 404, "not_found", "device_describe_unknown"),
        ),
        note="Lists only the organisations the person owns or administers.",
    ),
    Route(
        DEVICE,
        "POST",
        "/api/v1/device/requests/{user_code}/approve",
        "Approve it for an organisation",
        (
            _case("An owner, for their org", 200, None, "device_approve_owner"),
            _case("An admin, for their org", 200, None, "device_approve_admin"),
            _case("A member, for their org", 403, "forbidden", "device_approve_member"),
            _case("A viewer, for their org", 403, "forbidden", "device_approve_viewer"),
            _case(
                "Someone, for an org they are not in", 404, "not_found", "device_approve_outsider"
            ),
            _case("Signed out", 401, "unauthenticated", "device_approve_signed_out"),
            _case("An API token", 403, "session_required", "device_approve_token"),
        ),
        note="Makes an API token, so the rule is the token page's: a signed-in owner or admin.",
    ),
    Route(
        DEVICE,
        "POST",
        "/api/v1/device/requests/{user_code}/deny",
        "Refuse it",
        (
            _case("Signed in", 200, None, "device_deny"),
            _case("Signed out", 401, "unauthenticated", "device_deny_signed_out"),
            _case("An API token", 403, "session_required", "device_deny_token"),
        ),
    ),
    Route(
        CALLBACKS,
        "POST",
        "/api/v1/integrations/oauth/complete",
        "Finish connecting Linear or GitHub",
        (
            _case("The admin who started it", 200, None, "oauth_complete"),
            _case(
                "Someone else, with that admin's state", 422, "invalid_state", "oauth_other_user"
            ),
            _case("A state nobody was given", 422, "invalid_state", "oauth_unknown_state"),
            _case("Signed out", 401, "unauthenticated", "oauth_signed_out"),
            _case("An API token", 403, "session_required", "oauth_token"),
        ),
    ),
    Route(
        CALLBACKS,
        "POST",
        "/api/v1/integrations/github/webhook",
        "GitHub tells us about an installation",
        (
            _case("GitHub, signed with the App's secret", 204, None, "github_webhook"),
            _case("An unsigned request", 401, "unauthenticated", "github_webhook_unsigned"),
            _case("A wrong signature", 401, "unauthenticated", "github_webhook_forged"),
        ),
    ),
    Route(
        MCP,
        "POST",
        "/mcp",
        "An agent's tools",
        (
            _case("An API token", 200, None, "mcp_token"),
            _case("A dashboard session", 401, "unauthenticated", "mcp_session"),
            _case("Signed out", 401, "unauthenticated", "mcp_signed_out"),
            _case("A revoked token", 401, "unauthenticated", "mcp_revoked"),
        ),
        note="Each tool runs the organisation's route with the same token, so the tables above apply. "
        "The tool list shows only what the token's scopes allow.",
    ),
    Route(
        MCP, "GET", "/mcp", "No stream", (_case("Anyone", 405, "method_not_allowed", "mcp_get"),)
    ),
    Route(
        MCP,
        "DELETE",
        "/mcp",
        "No session to end",
        (_case("Anyone", 405, "method_not_allowed", "mcp_delete"),),
    ),
    Route(
        WIDGET,
        "POST",
        "/api/v1/sessions",
        "Start a report",
        (
            _case("A project's key, from an allowed origin", 201, None, "sdk_start"),
            *_SDK_COMMON,
            _case(
                "The key of one project, the origin of another",
                403,
                "origin_not_allowed",
                "sdk_cross_origin",
            ),
            _case("A key nobody made", 401, "invalid_key", "sdk_unknown_key"),
            _case("No key", 401, "invalid_key", "sdk_no_key"),
            _case("A suspended project's key", 401, "invalid_key", "sdk_suspended_project"),
            _case("A suspended organisation's key", 401, "invalid_key", "sdk_suspended_org"),
            _case("An organisation being deleted", 401, "invalid_key", "sdk_deleting_org"),
            _case("A dashboard session and no key", 401, "invalid_key", "sdk_bearer_only"),
            _case(
                "The built-in dev key, in production", 401, "invalid_key", "sdk_dev_key_production"
            ),
        ),
        note="`Origin` is a browser control, not authentication: scripts are held back by quotas and by revoking the key.",
    ),
    Route(
        WIDGET,
        "POST",
        "/api/v1/sessions/{session_id}/realtime",
        "Open the voice call",
        _session_cases(201, "sdk_realtime"),
    ),
    Route(
        WIDGET,
        "POST",
        "/api/v1/sessions/{session_id}/upload-url",
        "Get a URL to upload a recording chunk to",
        _session_cases(200, "sdk_upload"),
    ),
    Route(
        WIDGET,
        "POST",
        "/api/v1/sessions/{session_id}/events",
        "Send page-replay events",
        _session_cases(200, "sdk_events"),
    ),
    Route(
        WIDGET,
        "POST",
        "/api/v1/sessions/{session_id}/end",
        "End the report",
        _session_cases(200, "sdk_end"),
    ),
    Route(
        DEMO,
        "POST",
        "/api/v1/demo/status",
        "Whether the demo can take another report",
        (
            _case("The demo's key, from its origin", 200, None, "demo_status"),
            _case("A customer's key", 404, "not_found", "demo_status_customer"),
            _case(
                "The demo's key, from another origin",
                403,
                "origin_not_allowed",
                "demo_status_origin",
            ),
            _case("A key nobody made", 401, "invalid_key", "demo_status_unknown"),
        ),
    ),
    Route(
        DEMO,
        "POST",
        "/api/v1/demo/sessions/{session_id}",
        "A visitor's own report, redacted",
        (
            _case("The visitor's view token", 200, None, "demo_view"),
            _case("A wrong token", 404, "not_found", "demo_view_wrong"),
            _case("No token", 404, "not_found", "demo_view_none"),
            _case("Another visitor's token", 404, "not_found", "demo_view_other_visitor"),
            _case("A customer's key and session", 404, "not_found", "demo_view_customer"),
            _case(
                "The demo's key, a customer's session",
                404,
                "not_found",
                "demo_view_customer_session",
            ),
        ),
        note="Never the recording, the replay, the address or the user agent.",
    ),
    Route(
        STORAGE,
        "PUT",
        "/api/v1/storage/{key:path}",
        "Upload to the development disk",
        (
            _case("A URL this server signed", 200, None, "storage_put"),
            _case("No signature", 403, None, "storage_put_unsigned"),
            _case("A signature for another object", 403, None, "storage_put_other"),
            _case("Anyone, in production", 404, None, "storage_put_production"),
        ),
        note="Stands in for S3's presigned URLs outside production, where it does not exist.",
    ),
    Route(
        STORAGE,
        "GET",
        "/api/v1/storage/{key:path}",
        "Read from the development disk",
        (
            _case("A URL this server signed", 200, None, "storage_get"),
            _case("No signature", 403, None, "storage_get_unsigned"),
            _case("An upload's signature", 403, None, "storage_get_with_put"),
            _case("Anyone, in production", 404, None, "storage_get_production"),
        ),
    ),
)

OTHER_AREAS: Final = (
    HEALTH,
    SIGN_IN,
    INVITE_LINKS,
    DEVICE,
    CALLBACKS,
    MCP,
    WIDGET,
    DEMO,
    STORAGE,
)


def listed() -> set[tuple[str, str]]:
    """Every (method, path) the matrix has a row for, as the app spells them."""
    return {(r.method, r.full_path) for r in ORG_ROUTES} | {(r.method, r.path) for r in ROUTES}


# --- docs/access-control.md -------------------------------------------------------------------------

_INTRO = """\
# Access control

Who can do what in Showbug: every route of the API, and the answer each kind of caller gets.

This page is generated from `apps/api/tests/access_matrix.py`. Do not edit it by hand: change that file and run

```bash
cd apps/api && uv run python tests/access_matrix.py > ../../docs/access-control.md
```

`apps/api/tests/test_access_matrix.py` sends every cell below to the real API. It fails when an answer differs, when
a refused request still wrote something, when an answer carries something its reader must not see, and when the API
has a route this page does not list. `e2e/tests/roles.spec.ts` checks the same rules in the dashboard: what each
role sees, and that what is hidden is also refused.

## The callers

| Caller | Who it is |
| --- | --- |
| Owner, Admin, Member, Viewer | A person signed in at the dashboard who is a member of the organisation, with that role. Roles are ordered: viewer < member < admin < owner. |
| Not a member | A person signed in at the dashboard who is not in this organisation (they guessed or were sent an id). |
| Signed out | No credential. |
| Expired session | A dashboard session older than seven days. |
| Suspended org | The owner, signed in, of an organisation an operator suspended. |
| Org being deleted | The owner, signed in, after asking for the organisation to be deleted (it can be restored by an operator for seven days). |
| Token | An API token (`sbp_...`) an admin made for this organisation, holding every scope. |
| Owner's token | The same, made by an owner. It acts as an admin: a token never does what only an owner may. |
| Token, no scope | An admin's token holding every scope except this route's resource. |
| Token, read-only | An admin's token holding every `:read` scope and no `:write`. |
| Viewer's token | A token with every scope whose maker is a viewer today. |
| Other org's token | Another organisation's token, with every scope. |
| Revoked token, Expired token | A token that was revoked, or is past its expiry. |

## The rules behind the tables

- **A viewer reads.** Projects, keys, sessions, recordings, comments, integrations, the delivery log, members and the
  trends. A viewer also leaves the organisation and chooses their own emails.
- **A member also triages.** State, assignee and priority of sessions, saved views, comments.
- **An admin also sets things up.** Projects, keys, origins, integrations and connections, invites and roles of
  non-owners, API tokens, the audit log, the pending invites, deleting a session.
- **Only an owner** makes or removes an owner, invites one, chooses the data retention and deletes the organisation.
- **Not a member is `404`**, the same answer as an organisation that does not exist, so ids cannot be probed. A member
  whose role is too low gets `403`.
- **An API token never widens anything.** It works in one organisation (any other is `404`), needs the route's scope
  (`403 insufficient_scope`; `x:write` includes `x:read`), acts with its maker's role today and never above admin, and
  is refused where no scope exists (`403 session_required`): API tokens, new invite links, retention, deleting a
  session or the organisation, creating an organisation.
- **The order of the checks** is: credential (`401`), then for a token whether the route takes tokens at all (`403
  session_required`), its organisation (`404`) and its scope (`403 insufficient_scope`), then membership (`404`),
  then role (`403 forbidden`), then any rule inside the route.

In the tables of an organisation's routes, `200`, `201`, `202` and `204` are success. A bare `401` is
`unauthenticated`, a bare `403` is `forbidden` (the role is too low) and a bare `404` is `not_found`; any other
refusal shows its error code.
"""

_NEVER = """\
## What an answer never contains

Checked on every allowed cell above:

- **Secrets, to anyone**: a connection's Linear key or GitHub token, a webhook's signing secret, a Slack webhook URL,
  an API token's secret, an invite link's token, a dashboard session token, a password hash, or any stored hash or
  sealed value. The four that are shown once (a new API token, a new invite link, a new webhook's secret, a rotated
  one) are in the answer that makes them and in no later one.
- **Another organisation's data**: no name, email, key, token, session, comment or integration of an organisation
  the caller is not in. (`test_isolation_every_route.py` attacks this from the other side, with the other
  organisation's ids.)
- **To a member or viewer**: the addresses of people who were invited but have not joined, the names of API tokens,
  and the audit log. Those are an admin's.
- **Emails**: members see each other's name and email (the members list, comments, saved views' owners). Nobody sees
  the email of a person outside the organisation, except an admin reading the invites they sent.
"""

_USAGE = """\
## Usage (to verify when merged)

Usage tracking is being built on `feat/usage-tracking` and is not on `main`, so nothing below is tested yet. Its
brief says: `GET /api/v1/orgs/{org_id}/usage?period=`, read by owners and admins, not by members or viewers, and by
an API token if a scope is given to it.

| Route | Owner | Admin | Member | Viewer | Not a member | Signed out | Token |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /usage` | 200 | 200 | 403 `forbidden` | 403 `forbidden` | 404 `not_found` | 401 `unauthenticated` | to decide: a scope, or `403 session_required` |

When that branch merges, `test_every_route_of_the_api_is_in_the_matrix` fails until the route has a row in
`access_matrix.py`. Add it there, with the role and scope it was given, and regenerate this page. Things to check
then: the estimated cost is never in an owner's answer, the public demo's organisation is not in another
organisation's totals, and the dashboard's usage banner is shown to owners and admins only.
"""

_CLI = """\
## The operator's CLI

`python -m app.cli ...` (`apps/api/app/cli.py`) is not an HTTP surface: it runs on the server with the database's
credentials, so whoever can run it can do everything. It is how an operator sets a retention longer than an owner
can choose, restores an organisation inside its deletion grace period, and makes the public demo's project. None
of that is reachable through any route above.
"""


# The code a status carries unless the table says another.
_PLAIN: Final = {401: "unauthenticated", 403: "forbidden", 404: "not_found"}


def _short(cell: Cell) -> str:
    return str(cell.status) if _PLAIN.get(cell.status) == cell.code else str(cell)


# Cells the API answers wrongly today: (route id, caller) -> (the branch that fixes it, what happens instead). The
# tables say what should happen. Each fix has a test of its own that fails without it; the cell here is expected to
# fail until that branch is merged, and its entry is then deleted.
KNOWN_BUGS: Final[dict[tuple[str, str], tuple[str, str]]] = {
    ("DELETE /members/{user_id} (yourself)", "token-of-owner"): (
        "fix/access-token-owner-leave",
        "an owner's token removes the owner who made it (`204`) when the organisation has another owner",
    ),
}


def _known() -> list[str]:
    if not KNOWN_BUGS:
        return []
    out = [
        "## Not true yet\n",
        "The tables say what should happen. These cells do not hold until their fix is merged:\n",
    ]
    for (route_id, level), (branch, instead) in KNOWN_BUGS.items():
        out.append(f"- `{route_id}` as **{LEVEL_TITLES[level]}**: {instead}. Fixed on `{branch}`.")
    return [*out, ""]


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def render() -> str:
    out = [_INTRO]
    out.append("## An organisation's routes\n")
    out.append(f"All under `{ORG}`.\n")
    for area in AREAS:
        rows = [r for r in ORG_ROUTES if r.area == area]
        out.append(f"### {area}\n")
        out.append(_row(["Route", "What", "Token scope", *(LEVEL_TITLES[lv] for lv in LEVELS)]))
        out.append(_row(["---"] * (3 + len(LEVELS))))
        for r in rows:
            route = f"`{r.method} {r.path or '/'}`" + (f"<br>{r.case}" if r.case else "")
            scope = f"`{r.scope}`" if r.scope else "none: signed-in only"
            out.append(_row([route, r.what, scope, *(_short(expected(r, lv)) for lv in LEVELS)]))
        notes = [
            f"- `{r.method} {r.path or '/'}`{f' ({r.case})' if r.case else ''}: {r.note}"
            for r in rows
            if r.note
        ]
        if notes:
            out.append("")
            out.extend(notes)
        out.append("")
    out.append("## Everything else\n")
    out.append(
        "These routes are not about one organisation's members, so each row says who is calling.\n"
    )
    for area in OTHER_AREAS:
        out.append(f"### {area}\n")
        out.append(_row(["Route", "What", "Caller", "Answer"]))
        out.append(_row(["---"] * 4))
        for r in (r for r in ROUTES if r.area == area):
            for i, case in enumerate(r.cases):
                first = i == 0
                out.append(
                    _row(
                        [
                            f"`{r.method} {r.path}`" if first else "",
                            r.what if first else "",
                            case.who,
                            str(case.expect),
                        ]
                    )
                )
        notes = [f"- `{r.method} {r.path}`: {r.note}" for r in ROUTES if r.area == area and r.note]
        if notes:
            out.append("")
            out.extend(notes)
        out.append("")
    out.extend([*_known(), _NEVER, _USAGE, _CLI])
    return "\n".join(out).rstrip("\n") + "\n"


if __name__ == "__main__":
    print(render(), end="")
