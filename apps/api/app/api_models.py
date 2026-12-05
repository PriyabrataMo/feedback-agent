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
from pydantic.json_schema import SkipJsonSchema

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
        description="A fixed sentence for people and logs; never echoes your input.",
        examples=["Not found, or you do not have access to it."],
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
    scopes: list[str]
    expiresAt: datetime


class Me(Model):
    """Who the credential is. With an API token, `orgs` holds only the token's org and `token` describes it."""

    user: User
    orgs: list[OrgSummary]
    token: TokenInfo | None = None
    apiUrl: str | None = None
    loaderUrl: str | None = None
    dashboardUrl: str | None = None
    docsUrl: str | None = None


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


class InstallSnippet(Model):
    projectId: str = Field(examples=["prj_0123456789abcdef"])
    keyId: str = Field(examples=["key_0123456789abcdef"])
    publicKey: str = Field(examples=["pk_AbCd1234"])
    loaderUrl: str = Field(examples=["https://showbugai.com/sdk/loader.js"])
    apiUrl: str = Field(examples=["https://api.showbugai.com"])
    html: str = Field(
        description="The tag to put before </body> on every page that should show the widget."
    )
    nextApp: str = Field(
        description="For a Next.js app router: the Script element for app/layout.tsx (needs "
        '`import Script from "next/script"`).'
    )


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


class Origins(Model):
    origins: list[str] = Field(examples=[["https://app.example.com", "https://www.example.com"]])


# --- integrations -------------------------------------------------------------------------------------


class TestOutcome(Model):
    """How the last test of an integration or a connection went."""

    target: str | None = Field(
        default=None,
        description="What an integration's test reached: its repository or Linear team.",
    )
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


class SlackCreated(Model):
    destination: Destination


class Delivery(Model):
    id: str = Field(examples=["dlv_0123456789abcdef"])
    destinationId: str
    kind: Literal["linear", "github", "webhook", "slack"]
    sessionId: str
    event: Literal["session.completed", "ticket.created"]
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
    testIssue: bool = Field(
        default=False,
        description='A test made by "Send test issue": the issue it opened, closed again.',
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


class TestIssueResult(TestResult):
    externalId: str | None = Field(examples=["acme/shop#12", "ENG-123"])
    url: str | None
    closed: bool = Field(description="GitHub: closed again. Linear: archived.")
    closeError: str | None = Field(
        description="Why the issue could not be closed, when it could not."
    )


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
    ticketsPending: int = Field(
        description="Trackers this session is still on its way to (queued, retrying or being sent). "
        "`ticketStatus` is `created` from the first issue on, so look again while this is not zero.",
        examples=[0],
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
    mine: int = Field(
        description="Open sessions (new, triaged, in_progress) assigned to the caller, counted up to 1,000."
    )
    capped: bool = Field(description="True when either count stopped at 1,000.")


# --- saved views --------------------------------------------------------------------------------------

_VIEW_FILTER = (
    "A sessions-list filter: any of `project` (a project id), `status` (`active`, `ended`, `abandoned`), "
    "`triage` (`new`, `triaged`, `in_progress`, `resolved`, `ignored`, or `open` for the first three), "
    "`assignee` (`me`, `none` or a member's user id), `priority` (`urgent`, `high`, `medium`, `low`, `none`), "
    "`range` (`1`, `7` or `30`: started within that many days), `q` (search text, at most 100 characters) and "
    "`order` (`asc` for oldest first). `me` means whoever opens the view."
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


# --- insights -----------------------------------------------------------------------------------------


class FacetValue(Model):
    value: str = Field(examples=["Chrome"])
    count: int


class SessionFacets(Model):
    days: int
    total: int = Field(description="Sessions that match, counted up to 1,000.")
    facets: dict[
        Literal[
            "browser", "os", "device", "release", "environment", "host", "page", "user", "account"
        ],
        list[FacetValue],
    ] = Field(description="The most common values of each facet, most common first.")


class StatsTotals(Model):
    reports: int
    highSeverity: int = Field(description="Reports rated high or critical.")
    users: int = Field(description="Distinct identified users who reported.")
    untriaged: int = Field(description="Ended reports not triaged yet, of any date, up to 1,000.")


class StatsDay(Model):
    date: str = Field(examples=["2026-11-28"])
    total: int
    critical: int
    high: int
    medium: int
    low: int
    unknown: int


class PageCount(Model):
    page: str = Field(examples=["/orders/:id"])
    reports: int


class RequestCount(Model):
    request: str = Field(examples=["POST /api/orders 500"])
    reports: int


class DeliveryProblem(Model):
    destinationId: str
    projectId: str
    projectName: str | None
    kind: Literal["linear", "github", "webhook", "slack"]
    status: Literal["failing", "paused", "error"]
    lastError: str | None
    since: datetime | None


class DeliveryHealth(Model):
    succeeded: int
    failed: int
    pending: int
    problems: list[DeliveryProblem]


class OrgStats(Model):
    days: int
    from_: datetime = Field(alias="from")
    to: datetime
    totals: StatsTotals
    daily: list[StatsDay] = Field(description="Every day of the range, oldest first, UTC.")
    topPages: list[PageCount]
    topRequests: list[RequestCount]
    delivery: DeliveryHealth | None = Field(
        description="Null without `integrations:read`. Counts the deliveries of the range."
    )


# --- comments -----------------------------------------------------------------------------------------


class Person(Model):
    userId: str
    name: str | None
    email: str | None


class CommentAuthor(Person):
    pictureUrl: str | None


class Comment(Model):
    id: str = Field(examples=["cmt_0123456789abcdef"])
    sessionId: str
    projectId: str
    author: CommentAuthor
    body: str
    atMs: int | None = Field(
        description="Milliseconds from the start of the recording; null for the whole session."
    )
    mentions: list[Person]
    createdAt: datetime
    editedAt: datetime | None


class Comments(Model):
    comments: list[Comment]


# --- notifications ------------------------------------------------------------------------------------


class NotificationSwitches(Model):
    newReport: bool = Field(description="Every new report.")
    highSeverity: bool = Field(description="Reports rated high or critical.")
    failingDeliveries: bool = Field(
        description="An integration stopped delivering. Sent to admins and owners only."
    )
    mentions: bool = Field(description="Someone mentioned you in a comment.")


class NotificationPreferences(Model):
    preferences: NotificationSwitches
    defaults: NotificationSwitches
    email: str | None = Field(description="Where the emails go.")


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


class CreateKeyBody(Model):
    label: str | None = Field(default=None, max_length=80, examples=["Production"])


class AddOriginBody(Model):
    origin: str = Field(examples=["https://app.example.com"])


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
        description="A Slack incoming-webhook URL. Stored sealed and never returned.",
        examples=["https://hooks.slack.com/services/T000/B000/XXXX"],
    )
    minSeverity: Literal["any", "high"] = Field(
        default="any", description="`high` posts only reports rated high or critical."
    )


class CreateCommentBody(Model):
    body: str = Field(min_length=1, max_length=4000)
    atMs: int | None = Field(
        default=None, ge=0, description="Pin it to this moment of the recording."
    )
    mentions: list[str] = Field(
        default=[], max_length=20, description="User ids of members to notify."
    )


class UpdateCommentBody(Model):
    """Send only what changes."""

    body: str | None = Field(default=None, min_length=1, max_length=4000)
    mentions: list[str] | None = Field(default=None, max_length=20)


class UpdateNotificationPreferencesBody(Model):
    """Send only the switches that change."""

    newReport: bool | None = None
    highSeverity: bool | None = None
    failingDeliveries: bool | None = None
    mentions: bool | None = None


class UpdateIntegrationBody(Model):
    """Which fields apply depends on the integration's `kind`; others are rejected."""

    status: Literal["active", "paused"] | None = None
    teamId: str | None = Field(default=None, description="Linear.")
    teamName: str | None = Field(default=None, description="Linear.")
    labelIds: list[str] | None = Field(default=None, description="Linear.")
    linearProjectId: str | None = Field(default=None, description="Linear.")
    repo: str | None = Field(default=None, description="GitHub, `owner/name`.")
    repoId: str | None = Field(default=None, description="GitHub.")
    labels: list[str] | None = Field(default=None, description="GitHub labels, up to 10.")
    url: str | None = Field(default=None, description="Webhook, https; or Slack's webhook URL.")
    events: list[Literal["session.completed", "ticket.created"]] | None = Field(
        default=None, description="Webhook."
    )
    minSeverity: Literal["any", "high"] | None = Field(default=None, description="Slack.")


class UpdateSessionBody(Model):
    """Send only what changes. At least one field is required; `null` clears the assignee or the priority."""

    # `| SkipJsonSchema[None]`: optional, but never null (the schema says so; the route refuses a null).
    triage: TriageState | SkipJsonSchema[None] = None
    assigneeId: str | None = Field(
        default=None,
        description="A member's user id, or `null` to take the session off whoever has it.",
    )
    priority: Priority | None = Field(default=None, description="Or `null` to clear it.")


class BulkUpdateSessionsBody(UpdateSessionBody):
    """The same change for up to 100 sessions at once."""

    ids: list[str] = Field(min_length=1, max_length=100, examples=[["ses_0123456789abcdef"]])


class CreateViewBody(Model):
    name: str = Field(min_length=1, max_length=60, examples=["Urgent, still new"])
    filter: dict[str, Any] = Field(description=_VIEW_FILTER)
    shared: bool = Field(
        default=False, description="True shares it with everyone in the organisation."
    )


class UpdateViewBody(Model):
    """Send only what changes. At least one field is required. Only the owner changes a view."""

    name: str | SkipJsonSchema[None] = Field(default=None, min_length=1, max_length=60)
    filter: dict[str, Any] | SkipJsonSchema[None] = Field(
        default=None, description=f"Replaces the whole filter. {_VIEW_FILTER}"
    )
    shared: bool | SkipJsonSchema[None] = Field(
        default=None,
        description="Share it with the organisation, or take it back. An admin may also take someone "
        "else's shared view off the shared list (`false`); the owner then has it as a personal one.",
    )


REQUEST_MODELS: tuple[type[BaseModel], ...] = (
    CreateOrgBody,
    RenameOrgBody,
    ChangeRoleBody,
    CreateInviteBody,
    CreateProjectBody,
    UpdateProjectBody,
    CreateKeyBody,
    AddOriginBody,
    CreateTokenBody,
    ConnectLinearBody,
    ConnectGithubBody,
    StartConnectionBody,
    CreateIntegrationBody,
    CreateWebhookBody,
    UpdateIntegrationBody,
    UpdateSessionBody,
    BulkUpdateSessionsBody,
    CreateViewBody,
    UpdateViewBody,
    CreateSlackBody,
    CreateCommentBody,
    UpdateCommentBody,
    UpdateNotificationPreferencesBody,
)


# --- usage --------------------------------------------------------------------------------------------


class UsagePlan(Model):
    id: str = Field(examples=["pilot"])
    name: str
    reportsPerPeriod: int | None = Field(
        description="Reports included a period; null: no plan limit."
    )
    maxReportSeconds: int | None
    projects: int | None
    seats: int | None = Field(description="null: unlimited.")
    retentionDaysChoices: list[int]
    orgDailySessions: int | None
    features: list[str]
    overridden: list[str] = Field(description="Entitlements Showbug changed for this organisation.")


class UsedOf(Model):
    used: int
    included: int | None = None


class UsedAllowed(Model):
    used: int
    allowed: int | None


class RetentionMeter(Model):
    days: int
    max: int | None


class UsageMeters(Model):
    reports: UsedOf = Field(
        description="Completed reports: ended, not empty, with the voice call connected."
    )
    sessions: int
    voiceCalls: int
    voiceSeconds: int
    storageBytes: int = Field(
        description="Bytes of recording and replay stored by this period's sessions."
    )
    deliveries: int
    aiSummaries: int
    projects: UsedAllowed
    seats: UsedAllowed
    retention: RetentionMeter


class ProjectUsage(Model):
    projectId: str
    name: str | None = Field(description="null for a project that no longer exists.")
    reports: int
    sessions: int
    voiceSeconds: int
    storageBytes: int
    deliveries: int


class UsageTrendPoint(Model):
    period: str = Field(examples=["2026-12"])
    reports: int
    sessions: int
    voiceSeconds: int


class Usage(Model):
    period: str = Field(examples=["2026-12"], description="A calendar month in UTC.")
    current: bool
    periodStart: datetime
    periodEnd: datetime = Field(description="The first instant after the period.")
    plan: UsagePlan
    meters: UsageMeters
    percent: int | None = Field(description="Percent of the included reports used.")
    level: Literal["ok", "warning", "reached"] = Field(
        description="warning from 80%, reached from 100% (current period only). Nothing is refused."
    )
    byProject: list[ProjectUsage]
    trend: list[UsageTrendPoint] = Field(description="The last six periods, oldest first.")
