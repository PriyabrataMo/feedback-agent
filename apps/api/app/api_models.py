"""
The shapes of the management API, written down once for the OpenAPI document (app/openapi.py).

These models only *describe*. The routes still build plain dicts (the views in app/tenancy) and the
validation that decides which error code a bad value gets stays where it was; no request or response
passes through a model at runtime. tests/test_openapi.py closes the gap the other way: every answer a route
gives in the tests is parsed with its model here, so a view that drifts from its description fails a test.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .sessions import Priority, Session, TriageState

Role = Literal["viewer", "member", "admin", "owner"]
Cursor = Field(
    description="Pass as `cursor` to get the next page; null when this is the last page.",
    examples=[None],
)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- errors -----------------------------------------------------------------------------------------


class ErrorBody(Model):
    code: str = Field(description="A stable snake_case word to branch on.", examples=["not_found"])
    message: str = Field(
        description="A sentence for people and logs; it names the parameter or scope when there is one, "
        "and never echoes your input.",
        examples=["Not found, or you do not have access to it."],
    )
    field: str | None = Field(
        default=None,
        description="The parameter that was not acceptable, when the error is about one.",
        examples=["status"],
    )
    allowed: list[Any] | dict[str, Any] | None = Field(
        default=None,
        description="What that parameter may be: a list of values, or an object like "
        '`{"min": 1, "max": 200}` or `{"maxLength": 80}`.',
        examples=[["active", "ended", "abandoned"]],
    )
    requiredScope: str | None = Field(
        default=None,
        description="With `insufficient_scope`: the scope the token needs for this operation.",
        examples=["projects:write"],
    )


class Error(Model):
    """Every failure of the management API, whatever raised it."""

    error: ErrorBody


# --- who you are, organisations, members --------------------------------------------------------------


class User(Model):
    id: str = Field(examples=["usr_0123456789abcdef"])
    email: str
    name: str | None
    pictureUrl: str | None


class OrgSummary(Model):
    id: str = Field(examples=["org_0123456789abcdef"])
    name: str
    slug: str
    status: Literal["active", "suspended"]
    role: Role = Field(description="The caller's role (an API token's is capped at `admin`).")


class Org(OrgSummary):
    createdAt: datetime


class TokenInfo(Model):
    id: str
    name: str
    scopes: list[str] = Field(
        description="Everything the token may do: the scopes it was given, and the `:read` that each `:write` implies."
    )
    expiresAt: datetime


class Me(Model):
    """Who the credential is. With an API token, `orgs` holds only the token's org and `token` describes it."""

    user: User
    orgs: list[OrgSummary]
    token: TokenInfo | None = None
    apiUrl: str = Field(description="The API origin the widget's `data-api` and every client use.")
    loaderUrl: str = Field(description="The widget's loader script, for the install snippet.")
    dashboardUrl: str = Field(description="Where people sign in and see reports.")
    docsUrl: str = Field(description="The documentation. Every page is also served as Markdown.")


class Member(Model):
    userId: str
    role: Role
    email: str | None
    name: str | None
    pictureUrl: str | None
    joinedAt: datetime


class Members(Model):
    members: list[Member]


class RoleChanged(Model):
    userId: str
    role: Role


class Invite(Model):
    id: str = Field(examples=["inv_0123456789abcdef"])
    email: str
    role: Role
    status: Literal["pending", "accepted", "revoked"]
    emailStatus: Literal["queued", "sent", "failed"] | None = Field(
        description="Whether the invitation email went out; null for an invite made before email existed."
    )
    createdAt: datetime
    expiresAt: datetime


class CreatedInvite(Invite):
    token: str = Field(
        description="The invite secret. Shown once; a replay of the create omits it."
    )
    url: str = Field(description="The link to send the invitee. Shown once; a replay omits it.")


class Invites(Model):
    invites: list[Invite]


class Actor(Model):
    type: str = Field(examples=["user"])
    id: str


class AuditEvent(Model):
    id: str
    actor: Actor
    via: Actor | None = Field(
        description="Set when an API token made the change: `{type: api_token, id: tok_...}`."
    )
    action: str = Field(examples=["project.created"])
    target: dict[str, Any] | None
    meta: dict[str, Any] | None
    projectId: str | None
    at: datetime


class AuditEvents(Model):
    events: list[AuditEvent]
    nextCursor: str | None = Cursor


# --- API tokens ---------------------------------------------------------------------------------------


class ApiToken(Model):
    id: str = Field(examples=["tok_0123456789abcdef"])
    name: str
    scopes: list[str] = Field(examples=[["projects:read", "sessions:read"]])
    hint: str = Field(description="The last four characters of the secret, to tell tokens apart.")
    status: Literal["active", "revoked", "expired"]
    createdAt: datetime
    expiresAt: datetime
    lastUsedAt: datetime | None
    revokedAt: datetime | None
    createdBy: str = Field(description="The user the token acts for.")


class CreatedApiToken(ApiToken):
    token: str = Field(
        description="The token itself, `sbp_` and 43 characters. Shown here once and never stored.",
    )


class ScopeInfo(Model):
    name: str = Field(examples=["projects:write"])
    description: str


class ApiTokens(Model):
    tokens: list[ApiToken]
    scopes: list[ScopeInfo] = Field(description="Every scope a new token can be given.")


# --- projects, origins, keys --------------------------------------------------------------------------


class Limits(Model):
    max_session_seconds: int = Field(examples=[180])
    max_sessions_per_hour: int = Field(examples=[30])
    max_sessions_per_month: int = Field(examples=[1000])
    max_sessions_per_ip_hour: int = Field(examples=[10])


class ProjectKey(Model):
    id: str = Field(examples=["key_0123456789abcdef"])
    publicKey: str = Field(
        description="Goes in the page's script tag; not a secret.", examples=["pk_AbCd1234"]
    )
    label: str | None
    status: Literal["active", "revoked"]
    createdAt: datetime
    revokedAt: datetime | None
    lastUsedAt: datetime | None


class ProjectKeys(Model):
    keys: list[ProjectKey]


class Project(Model):
    id: str = Field(examples=["prj_0123456789abcdef"])
    name: str
    slug: str
    status: Literal["active", "suspended"]
    allowedOrigins: list[str] = Field(examples=[["https://app.example.com"]])
    reviewRequired: bool
    limits: Limits
    createdAt: datetime
    updatedAt: datetime | None


class ProjectWithKeys(Project):
    keys: list[ProjectKey]


class Projects(Model):
    projects: list[Project]


class ProjectDeletion(Model):
    """A project that is being deleted: hidden at once, erased for good when `purgeAfter` has passed."""

    status: Literal["deleting"]
    purgeAfter: datetime = Field(
        description="When the worker erases it. Until then an operator can restore it."
    )


class InstallSnippet(Model):
    """The code that installs the widget on a page, with one of the project's active keys in it."""

    projectId: str
    projectName: str
    framework: Literal["html", "next-app", "react"] = Field(description="The one you asked for.")
    snippet: str = Field(description="The snippet for `framework`.")
    html: str = Field(description="A script tag for any HTML page; goes before `</body>`.")
    nextjs: str = Field(description="`app/layout.tsx` for a Next.js App Router app.")
    react: str = Field(description="A component for any React app; render it once near the root.")
    loaderUrl: str = Field(description="The widget's loader script (`src`).")
    apiUrl: str = Field(description="The API origin the widget talks to (`data-api`).")
    publicKey: str = Field(
        description="The key in the snippet (`data-key`).", examples=["pk_AbCd1234"]
    )
    keyId: str = Field(examples=["key_0123456789abcdef"])
    allowedOrigins: list[str] = Field(
        description="Pages allowed to use the key. The page you install on must be one of them."
    )
    docsUrl: str = Field(description="The installation guide, which an agent can read as Markdown.")


class Origins(Model):
    origins: list[str] = Field(examples=[["https://app.example.com", "https://www.example.com"]])


class InstallCheck(Model):
    check: Literal["page", "tag", "key", "api", "origin", "loader"] = Field(
        description="`page` could be read, `tag` the loader script is in it, `key` it is one of the project's "
        "active keys, `api` its `data-api` is this API, `origin` the page's origin is allowed, `loader` the "
        "loader script is served."
    )
    ok: bool
    fix: str | None = Field(description="What to do about it, when the check failed.")
    detail: str | None = Field(description="A short fact: what was found.")


class InstallVerification(Model):
    ok: bool = Field(description="True when every check passed.")
    url: str
    origin: str = Field(
        description="The page's origin, which must be one of the project's allowed origins."
    )
    checks: list[InstallCheck]


# --- integrations -------------------------------------------------------------------------------------


class TestOutcome(Model):
    """How the last test of an integration or a connection went."""

    at: datetime
    ok: bool
    code: int | None
    latencyMs: int
    error: str | None


class DestinationHealth(Model):
    failures: int
    openUntil: datetime | None
    lastError: str | None
    lastErrorAt: datetime | None
    lastOkAt: datetime | None
    lastTest: TestOutcome | None


class ConnectionHealth(Model):
    lastError: str | None
    lastErrorAt: datetime | None
    lastOkAt: datetime | None
    lastTest: TestOutcome | None


class ConnectionUse(Model):
    projectId: str
    projectName: str
    destinationId: str


class Connection(Model):
    """The org's one connection to a Linear workspace or a GitHub account or installation."""

    id: str = Field(examples=["con_0123456789abcdef"])
    kind: Literal["linear", "github"]
    auth: Literal["oauth", "api_key", "app", "pat"]
    status: Literal["active", "error"] = Field(
        description="`error`: the provider refused the credentials, so everything sending through it stops."
    )
    account: dict[str, Any] = Field(description="Who it is connected as. Never a secret.")
    health: ConnectionHealth
    usedBy: list[ConnectionUse] | None = Field(
        default=None, description="The projects whose destinations send through it."
    )
    createdAt: datetime
    updatedAt: datetime | None


class ConnectionSummary(Model):
    """A connection as a destination shows it."""

    id: str
    kind: Literal["linear", "github"]
    auth: Literal["oauth", "api_key", "app", "pat"]
    status: Literal["active", "error"]
    account: dict[str, Any]
    health: ConnectionHealth
    createdAt: datetime
    updatedAt: datetime | None


class Providers(Model):
    linear: dict[str, bool]
    github: dict[str, bool]
    webhook: dict[str, list[str]]


class Connections(Model):
    connections: list[Connection]
    providers: Providers = Field(description="Which connection methods this server offers.")


class Destination(Model):
    id: str = Field(examples=["dst_0123456789abcdef"])
    kind: Literal["linear", "github", "webhook", "slack"]
    status: Literal["setup", "active", "paused", "error"] = Field(
        description="`paused` holds reports until it is resumed; `error` means its connection needs attention."
    )
    auth: Literal["oauth", "api_key", "app", "pat", "secret"]
    account: dict[str, Any] = Field(description="Who it is connected as. Never a secret.")
    connection: ConnectionSummary | None = Field(
        description="The connection a Linear or GitHub destination sends through; null for a webhook."
    )
    config: dict[str, Any] = Field(
        description="What was picked: team, repository, webhook URL, events."
    )
    health: DestinationHealth
    previousSecretUntil: datetime | None
    createdAt: datetime
    updatedAt: datetime | None


class Integrations(Model):
    destinations: list[Destination]
    providers: Providers = Field(description="Which connection methods this server offers.")


class WebhookSecret(Model):
    destination: Destination
    secret: str = Field(
        description="The signing secret. Shown once; a replay of the create omits it. "
        "Verify deliveries with it (docs: tickets)."
    )


class SlackIntegration(Model):
    destination: Destination = Field(
        description="The new destination. The Slack URL is not in it, now or ever: it is the credential."
    )


class Delivery(Model):
    id: str = Field(examples=["dlv_0123456789abcdef"])
    destinationId: str
    kind: Literal["linear", "github", "webhook", "slack"]
    sessionId: str | None = Field(description="Null for a test event, which is about no session.")
    event: Literal["session.completed", "ticket.created", "ping"] = Field(
        description="`ping` is a test event (`test` is true): what a webhook was sent, or a check of a connection."
    )
    eventId: str
    status: Literal["pending", "running", "succeeded", "dead", "cancelled"]
    attempts: int
    maxAttempts: int
    nextAttemptAt: datetime | None
    lastError: str | None
    lastCode: int | None
    lastLatencyMs: int | None
    externalId: str | None
    externalUrl: str | None
    createdAt: datetime
    updatedAt: datetime | None
    test: bool = Field(
        default=False, description="A test event made from the dashboard, not a report."
    )
    sessionTitle: str | None = Field(
        default=None,
        description="What the session is called: its title, else the start of its summary.",
    )


class Deliveries(Model):
    deliveries: list[Delivery]
    nextCursor: str | None = Cursor


class TestResult(Model):
    ok: bool
    code: int | None
    latencyMs: int
    error: str | None


class OAuthStart(Model):
    url: str = Field(
        description="Open this in a browser to authorise; the dashboard finishes the flow."
    )


class IntegrationOptions(Model):
    """Live pickers from the provider. Linear: teams, labels, projects. GitHub: repos, labels."""

    model_config = ConfigDict(extra="allow")


# --- sessions -----------------------------------------------------------------------------------------


class SessionTicket(Model):
    kind: Literal["linear", "github"]
    externalId: str | None = Field(examples=["ENG-123"])
    url: str | None


class SessionDetail(Session):
    mediaChunks: int = Field(description="Stored video chunks.")
    replaySegments: int = Field(description="Stored page-replay segments.")
    tickets: list[SessionTicket] = Field(
        description="The issues this session made, one for each tracker that created one."
    )


class Sessions(Model):
    sessions: list[Session]
    nextCursor: str | None = Cursor
    total: int | None = Field(
        description="How many sessions match the filters, counted up to 1,000. Only on the first page; "
        "null on the pages after it.",
        examples=[42],
    )
    totalCapped: bool | None = Field(
        description="True when `total` stopped counting at 1,000, so at least that many match. Only on "
        "the first page.",
        examples=[False],
    )


class TicketRetry(Model):
    ticketStatus: str | None
    queued: int = Field(
        description="Deliveries queued now: failed ones again, and first ones for new destinations."
    )


class SessionTriage(Model):
    """Where a session stands after a triage change."""

    id: str = Field(examples=["ses_0123456789abcdef"])
    triage: TriageState
    assigneeId: str | None = Field(description="A member's user id; null when nobody has it.")
    priority: Priority | None = Field(description="Null when none was set.")


class BulkUpdated(Model):
    updated: int = Field(description="How many sessions were changed.")
    unchanged: int = Field(description="How many already had the values asked for.")
    missing: list[str] = Field(
        description="Ids that name no session of this organisation. Nothing is done for them."
    )


class TriageCounts(Model):
    new: int = Field(description="Sessions still in `new`, counted up to 1,000.")
    mine: int = Field(description="Sessions assigned to the caller, counted up to 1,000.")
    capped: bool = Field(description="True when either count stopped at 1,000.")


# --- comments -----------------------------------------------------------------------------------------


class CommentMention(Model):
    userId: str = Field(examples=["usr_0123456789abcdef"])
    name: str | None
    email: str | None


class CommentAuthor(CommentMention):
    pictureUrl: str | None


class Comment(Model):
    id: str = Field(examples=["cmt_0123456789abcdef"])
    sessionId: str
    projectId: str
    author: CommentAuthor
    body: str
    atMs: int | None = Field(
        description="Milliseconds from the start of the recording the comment is pinned to; null for the "
        "whole session."
    )
    mentions: list[CommentMention] = Field(description="The members this comment mentions.")
    createdAt: datetime
    editedAt: datetime | None


class Comments(Model):
    comments: list[Comment] = Field(description="Oldest first, at most 500.")


# --- sending a session to a tracker -------------------------------------------------------------------


class IssueDestination(Model):
    id: str = Field(examples=["dst_0123456789abcdef"])
    kind: Literal["linear", "github"]
    name: str = Field(
        description="Where it goes, to choose by: the GitHub repository or the Linear team.",
        examples=["acme/web"],
    )


class IssueDraft(Model):
    """What the trackers would receive for a session, and where it could go."""

    title: str
    body: str = Field(
        description="Markdown: the summary, steps to reproduce, context and a transcript excerpt."
    )
    destinations: list[IssueDestination] = Field(
        description="The project's active Linear and GitHub destinations; empty when it has none."
    )


class IssueQueued(Model):
    deliveryId: str = Field(
        description="The delivery in the log (`listDeliveries`). The issue shows under the session's "
        "`tickets` once the tracker has made it.",
        examples=["dlv_0123456789abcdef"],
    )
    status: Literal["pending"]


# --- saved views --------------------------------------------------------------------------------------

_VIEW_FILTER = (
    "A sessions-list filter: any of `project` (a project id), `status` (`active`, `ended`, `abandoned`), "
    "`triage` (`new`, `triaged`, `in_progress`, `resolved`, `ignored`), `assignee` (`me`, `none` or a "
    "member's user id), `priority` (`urgent`, `high`, `medium`, `low`, `none`), `range` (`1`, `7` or `30`: "
    "created within that many days), `q` (search text, at most 100 characters) and `order` (`asc` for "
    "oldest first). `me` means whoever opens the view."
)


class SavedView(Model):
    id: str = Field(examples=["viw_0123456789abcdef"])
    name: str
    shared: bool = Field(description="True: everyone in the organisation sees it.")
    filter: dict[str, Any] = Field(description=_VIEW_FILTER)
    ownerId: str
    ownerName: str | None = Field(
        description="The owner's name, or their email address when they have no name; null if the account is gone."
    )
    mine: bool = Field(description="Whether the caller made it.")
    createdAt: datetime
    updatedAt: datetime


class SavedViews(Model):
    views: list[SavedView] = Field(
        description="The caller's own views first, then the ones shared by others, each by name."
    )


# --- sharing a session --------------------------------------------------------------------------------


class SessionShare(Model):
    """A link that opens one session, read-only, for anyone who holds it, until it expires or is revoked."""

    id: str = Field(examples=["shr_0123456789abcdef"])
    createdBy: str = Field(description="The user who made the link.")
    createdAt: datetime
    expiresAt: datetime
    revokedAt: datetime | None
    status: Literal["active", "expired", "revoked"]


class CreatedSessionShare(SessionShare):
    token: str = Field(
        description="The link's secret, `shl_` and 43 characters. Shown once; a replay of the create omits it."
    )
    url: str = Field(
        description="The link to send to people outside the organisation. Shown once; a replay of the create omits it."
    )


class SessionShares(Model):
    shares: list[SessionShare] = Field(
        description="The session's links, newest first, at most 50: live, expired and revoked."
    )


# --- request bodies -----------------------------------------------------------------------------------


class CreateOrgBody(Model):
    name: str = Field(min_length=1, max_length=120, examples=["Acme"])


class RenameOrgBody(Model):
    name: str = Field(min_length=1, max_length=120)


class ChangeRoleBody(Model):
    role: Role


class CreateInviteBody(Model):
    email: str = Field(examples=["dana@example.com"])
    role: Role = Field(description="Only an owner can invite an owner, and an API token never can.")


class CreateProjectBody(Model):
    name: str = Field(min_length=1, max_length=120, examples=["Marketing site"])
    allowedOrigins: list[str] = Field(
        default=[],
        max_length=50,
        description="Pages allowed to use the project's keys: `scheme://host[:port]`, no path.",
        examples=[["https://www.example.com"]],
    )


class UpdateProjectBody(Model):
    """Send only what changes. At least one field is required."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    allowedOrigins: list[str] | None = Field(
        default=None,
        max_length=50,
        description="Replaces the whole list; see the origins endpoints.",
    )
    reviewRequired: bool | None = None
    status: Literal["active", "suspended"] | None = Field(
        default=None, description="`suspended` stops the project's widgets accepting reports."
    )
    limits: dict[str, int] | None = Field(
        default=None,
        description="Any of max_session_seconds (30-600), max_sessions_per_hour (0-300), "
        "max_sessions_per_month (0-10000), max_sessions_per_ip_hour (0-60).",
    )


class DeleteProjectBody(Model):
    confirm: str = Field(
        description="The project's slug (`slug` in the project), so a copied request cannot delete the wrong one.",
        examples=["marketing-site"],
    )


class CreateKeyBody(Model):
    label: str | None = Field(default=None, max_length=80, examples=["Production"])


class AddOriginBody(Model):
    origin: str = Field(examples=["https://app.example.com"])


class VerifyInstallBody(Model):
    url: str = Field(
        description="The page that should have the widget, for example your home page.",
        examples=["https://app.example.com/"],
    )
    html: str | None = Field(
        default=None,
        max_length=1_000_000,
        description="The page's HTML, when you fetched it yourself: the only way to check `localhost` or a "
        "page behind a login. Without it the server fetches `url`, which must be a public address.",
    )


class CreateTokenBody(Model):
    name: str = Field(min_length=1, max_length=80, examples=["CI deploy"])
    scopes: list[str] = Field(min_length=1, examples=[["projects:read", "sessions:read"]])
    expiresInDays: int = Field(default=30, ge=1, le=365)


class ConnectLinearBody(Model):
    apiKey: str = Field(max_length=200, description="A Linear personal API key.")


class ConnectGithubBody(Model):
    token: str = Field(max_length=300, description="A GitHub token that can create issues.")


class StartConnectionBody(Model):
    projectId: str | None = Field(
        default=None,
        description="The project to return to after authorising, if you started there.",
    )


class CreateIntegrationBody(Model):
    """A Linear or GitHub destination: a connection and where in it reports go."""

    kind: Literal["linear", "github"]
    connectionId: str = Field(description="One of the org's connections of the same kind.")
    teamId: str | None = Field(default=None, description="Linear.")
    teamName: str | None = Field(default=None, description="Linear.")
    labelIds: list[str] | None = Field(default=None, description="Linear.")
    linearProjectId: str | None = Field(default=None, description="Linear.")
    repo: str | None = Field(default=None, description="GitHub, `owner/name`.")
    repoId: str | None = Field(default=None, description="GitHub.")
    labels: list[str] | None = Field(default=None, description="GitHub labels, up to 10.")


class CreateWebhookBody(Model):
    url: str = Field(description="An https URL.", examples=["https://example.com/hooks/showbug"])
    events: list[Literal["session.completed", "ticket.created"]] | None = Field(
        default=None, description="Defaults to all events."
    )


class CreateSlackBody(Model):
    url: str = Field(
        description="A Slack incoming-webhook URL: https://hooks.slack.com/services/... (Slack: Apps, "
        "Incoming Webhooks). It is stored encrypted and never shown again.",
        examples=["https://hooks.slack.com/services/your/webhook/path"],
    )
    minSeverity: Literal["any", "high"] | None = Field(
        default=None,
        description="`high` posts only high and critical reports; `any` (the default) posts every report.",
    )
    label: str | None = Field(
        default=None,
        max_length=80,
        description="What to call it on the dashboard, such as the channel's name.",
        examples=["#bugs"],
    )


class UpdateIntegrationBody(Model):
    """Which fields apply depends on the integration's `kind`; others are rejected."""

    status: Literal["active", "paused"] | None = None
    minSeverity: Literal["any", "high"] | None = Field(default=None, description="Slack.")
    label: str | None = Field(default=None, max_length=80, description="Slack.")
    teamId: str | None = Field(default=None, description="Linear.")
    teamName: str | None = Field(default=None, description="Linear.")
    labelIds: list[str] | None = Field(default=None, description="Linear.")
    linearProjectId: str | None = Field(default=None, description="Linear.")
    repo: str | None = Field(default=None, description="GitHub, `owner/name`.")
    repoId: str | None = Field(default=None, description="GitHub.")
    labels: list[str] | None = Field(default=None, description="GitHub labels, up to 10.")
    url: str | None = Field(default=None, description="Webhook, https. Slack, the incoming-webhook URL.")
    events: list[Literal["session.completed", "ticket.created"]] | None = Field(
        default=None, description="Webhook."
    )


# --- notifications (the response and the body of the caller's own choices) ----------------------------


class NotificationFlags(Model):
    newReport: bool = Field(description="An email for every new report.")
    highSeverity: bool = Field(description="An email for every high or critical report.")
    failingDeliveries: bool = Field(
        description="An email when deliveries to an integration keep failing. Only admins and owners get it."
    )
    mentions: bool = Field(description="An email when someone mentions you in a comment.")


class NotificationPreferences(Model):
    """Which emails the caller gets from this organisation. Each person chooses for themselves."""

    preferences: NotificationFlags
    defaults: NotificationFlags = Field(description="What applies until the caller changes it.")
    email: str = Field(description="Where the emails go: the caller's own address.")


class UpdateNotificationPreferencesBody(Model):
    """Send only what changes. At least one field is required."""

    newReport: bool | None = None
    highSeverity: bool | None = None
    failingDeliveries: bool | None = None
    mentions: bool | None = None


class UpdateSessionBody(Model):
    """Send only what changes. At least one field is required; `null` clears the assignee or the priority."""

    triage: TriageState | None = None
    assigneeId: str | None = Field(
        default=None, description="A member's user id, or `null` to take the session off whoever has it."
    )
    priority: Priority | None = Field(default=None, description="Or `null` to clear it.")


class BulkUpdateSessionsBody(UpdateSessionBody):
    """The same change for up to 100 sessions at once."""

    ids: list[str] = Field(min_length=1, max_length=100, examples=[["ses_0123456789abcdef"]])


class CreateIssueBody(Model):
    destinationId: str = Field(
        description="One of `destinations` from `getSessionIssueDraft`.",
        examples=["dst_0123456789abcdef"],
    )
    title: str = Field(
        min_length=1, max_length=200, examples=["Pay button does nothing on checkout"]
    )
    body: str = Field(
        min_length=1,
        max_length=20000,
        description="Markdown. What the tracker receives as the issue's description.",
    )


class CreateCommentBody(Model):
    body: str = Field(min_length=1, max_length=4000, examples=["The spinner never stops here."])
    atMs: int | None = Field(
        default=None,
        ge=0,
        le=3_600_000,
        description="Pin the comment to this moment of the recording, in milliseconds from its start.",
    )
    mentions: list[str] = Field(
        default=[],
        max_length=20,
        description="User ids of the members to mention. Each must be a member of the organisation.",
    )


class UpdateCommentBody(Model):
    """Send only what changes. Only the author can edit a comment."""

    body: str | None = Field(default=None, min_length=1, max_length=4000)
    mentions: list[str] | None = Field(
        default=None, max_length=20, description="Replaces the mentioned members."
    )


class CreateViewBody(Model):
    name: str = Field(min_length=1, max_length=60, examples=["Urgent, still new"])
    filter: dict[str, Any] = Field(description=_VIEW_FILTER)
    shared: bool = Field(
        default=False, description="True shares it with everyone in the organisation."
    )


class UpdateViewBody(Model):
    """Send only what changes. At least one field is required. Only the owner changes a view."""

    name: str | None = Field(default=None, min_length=1, max_length=60)
    filter: dict[str, Any] | None = Field(
        default=None, description=f"Replaces the whole filter. {_VIEW_FILTER}"
    )
    shared: bool | None = Field(
        default=None,
        description="Share it with the organisation, or take it back. An admin may also take someone "
        "else's shared view off the shared list (`false`); the owner then has it as a personal one.",
    )


class CreateSessionShareBody(Model):
    expiresInDays: int = Field(
        default=7, ge=1, le=30, description="How long the link works, in days (1 to 30)."
    )


REQUEST_MODELS: tuple[type[BaseModel], ...] = (
    CreateCommentBody,
    UpdateCommentBody,
    UpdateSessionBody,
    BulkUpdateSessionsBody,
    CreateIssueBody,
    CreateViewBody,
    UpdateViewBody,
    CreateOrgBody,
    RenameOrgBody,
    ChangeRoleBody,
    CreateInviteBody,
    CreateProjectBody,
    UpdateProjectBody,
    DeleteProjectBody,
    CreateKeyBody,
    AddOriginBody,
    VerifyInstallBody,
    CreateTokenBody,
    ConnectLinearBody,
    ConnectGithubBody,
    StartConnectionBody,
    CreateIntegrationBody,
    CreateWebhookBody,
    CreateSlackBody,
    UpdateIntegrationBody,
    UpdateNotificationPreferencesBody,
    CreateSessionShareBody,
)


# One realistic body for each request model, shown beside it in the OpenAPI document. tests/test_openapi.py
# checks that every request model has one and that each example is accepted by its model.
REQUEST_EXAMPLES: dict[str, dict[str, Any]] = {
    "CreateCommentBody": {
        "body": "The spinner never stops here. @Dana can you look?",
        "atMs": 42000,
        "mentions": ["usr_0123456789abcdef"],
    },
    "UpdateCommentBody": {"body": "The spinner never stops here, even after a reload."},
    "UpdateSessionBody": {
        "triage": "in_progress",
        "assigneeId": "usr_0123456789abcdef",
        "priority": "high",
    },
    "BulkUpdateSessionsBody": {
        "ids": ["ses_0123456789abcdef", "ses_fedcba9876543210"],
        "triage": "resolved",
    },
    "CreateIssueBody": {
        "destinationId": "dst_0123456789abcdef",
        "title": "Pay button does nothing on checkout",
        "body": "## Summary\nThe user clicked Pay and nothing happened.",
    },
    "CreateViewBody": {
        "name": "Urgent, still new",
        "filter": {"triage": "new", "priority": "urgent", "range": "7"},
        "shared": True,
    },
    "UpdateViewBody": {"name": "Urgent and untouched"},
    "CreateOrgBody": {"name": "Acme"},
    "RenameOrgBody": {"name": "Acme Inc"},
    "ChangeRoleBody": {"role": "admin"},
    "CreateInviteBody": {"email": "dana@example.com", "role": "member"},
    "CreateProjectBody": {
        "name": "Marketing site",
        "allowedOrigins": ["https://www.example.com", "http://localhost:3000"],
    },
    "UpdateProjectBody": {"reviewRequired": True},
    "DeleteProjectBody": {"confirm": "marketing-site"},
    "CreateKeyBody": {"label": "Production"},
    "AddOriginBody": {"origin": "https://app.example.com"},
    "VerifyInstallBody": {"url": "https://app.example.com/"},
    "CreateTokenBody": {
        "name": "CI deploy",
        "scopes": ["projects:read", "sessions:read"],
        "expiresInDays": 90,
    },
    "ConnectLinearBody": {"apiKey": "lin_api_XXXXXXXXXXXXXXXXXXXXXXXX"},
    "ConnectGithubBody": {"token": "github_pat_XXXXXXXXXXXXXXXXXXXXXXXX"},
    "StartConnectionBody": {"projectId": "prj_0123456789abcdef"},
    "CreateIntegrationBody": {
        "kind": "github",
        "connectionId": "con_0123456789abcdef",
        "repo": "acme/web",
        "labels": ["bug"],
    },
    "CreateWebhookBody": {
        "url": "https://example.com/hooks/showbug",
        "events": ["session.completed", "ticket.created"],
    },
    "CreateSlackBody": {
        "url": "https://hooks.slack.com/services/your/webhook/path",
        "minSeverity": "high",
        "label": "#bugs",
    },
    "UpdateIntegrationBody": {"status": "paused"},
    "UpdateNotificationPreferencesBody": {"newReport": True, "failingDeliveries": False},
    "CreateSessionShareBody": {"expiresInDays": 7},
}
