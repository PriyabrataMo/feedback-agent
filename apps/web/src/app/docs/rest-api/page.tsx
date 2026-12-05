import { CodeBlock } from "@/components/app/copy";
import { DocPage } from "../_components/doc-page";
import { A, C, H3, RefTable, Section, Ul } from "../_components/prose";
import { OriginCode, WithOrigins } from "../_components/with-origins";
import type { Origins } from "../_lib/origins";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/rest-api");

const TOC = [
  ["base", "Base URLs"],
  ["auth", "Authentication"],
  ["errors", "Errors"],
  ["pagination", "Pagination"],
  ["idempotency", "Idempotency"],
  ["rate-limits", "Rate limits"],
  ["openapi", "OpenAPI"],
  ["examples", "Examples"],
  ["reference", "Endpoint reference"],
] as const;

function Codes({ list }: { list: readonly string[] }) {
  return list.map((code, i) => (
    <span key={code}>
      {i > 0 && ", "}
      <C>{code}</C>
    </span>
  ));
}

const ENVIRONMENTS = [
  ["Production", "https://api.showbugai.com", "https://app.showbugai.com"],
  [
    "Preprod",
    "https://preprod-api.showbugai.com",
    "https://preprod.showbugai.com",
  ],
  ["Dev", "https://dev-api.showbugai.com", "https://dev.showbugai.com"],
] as const;

const ERROR = `{
  "error": {
    "code": "insufficient_scope",
    "message": "This API token does not have the scope this endpoint needs."
  }
}`;

const ERRORS: readonly (readonly [
  status: string,
  codes: readonly string[],
  meaning: React.ReactNode,
])[] = [
  [
    "400, 422",
    ["bad_json", "invalid", "invalid_*"],
    <>
      The body is not valid JSON, or a field or parameter is not acceptable. The{" "}
      <C>invalid_</C> codes name the problem, such as <C>invalid_email</C> or{" "}
      <C>invalid_cursor</C>. Fix the request; sending it again unchanged fails
      again.
    </>,
  ],
  [
    "401",
    ["unauthenticated"],
    <>
      The token is missing, malformed, unknown, expired or revoked. Check the
      header, then the token’s status under Settings → API tokens. Create a new
      token if it has expired or been revoked.
    </>,
  ],
  [
    "403",
    ["insufficient_scope"],
    <>
      The token does not have the scope the endpoint needs (see the{" "}
      <A href="#reference">endpoint reference</A>). Scopes cannot be added to an
      existing token: create one that has it.
    </>,
  ],
  [
    "403",
    ["forbidden"],
    "The token’s creator does not have the role this needs. A token acts with its creator’s current role, up to admin.",
  ],
  [
    "403",
    ["owner_required"],
    "Only an owner can do this, such as changing an owner’s role. A token never acts as an owner, so do it in the dashboard.",
  ],
  [
    "403",
    ["session_required"],
    "The endpoint is only for a person signed in to the dashboard, such as managing tokens or creating an organisation.",
  ],
  [
    "403",
    ["org_suspended"],
    "The organisation is suspended. Contact Showbug support.",
  ],
  [
    "404",
    ["not_found"],
    "The thing does not exist, or belongs to another organisation. The two answers are identical on purpose. Check the ids, and that the token is for this organisation.",
  ],
  [
    "409",
    [
      "project_limit",
      "key_limit",
      "member_limit",
      "invite_limit",
      "token_limit",
      "too_many_destinations",
    ],
    <>
      A limit is reached. Revoke or remove something first. See{" "}
      <A href="/docs/limits">Limits and quotas</A>.
    </>,
  ],
  [
    "409",
    ["already_member", "last_owner", "slug_taken"],
    "The request conflicts with the current state: the person is already a member, the last owner cannot be demoted or removed, or the name is taken.",
  ],
  [
    "409",
    ["idempotency_in_progress"],
    "A request with the same Idempotency-Key is still running. Send yours again after a second.",
  ],
  ["413", ["too_large"], "The request body is over 16 KB."],
  [
    "422",
    ["idempotency_key_reused"],
    "The Idempotency-Key was already used for a different request. Use a new key.",
  ],
  [
    "422",
    [
      "provider_refused",
      "provider_unavailable",
      "webhook_https_required",
      "webhook_private_address",
    ],
    "An integration was refused. The provider (Linear or GitHub) rejected the credentials or could not be reached, or the webhook URL is not acceptable: it must use https and must not point at a private or internal address.",
  ],
  [
    "429",
    ["rate_limited"],
    "The token made more than 120 requests in a minute. Wait the number of seconds in Retry-After, then retry.",
  ],
  [
    "500",
    ["internal"],
    "A fault on Showbug’s side. Retry once; if it keeps happening, contact support.",
  ],
  [
    "503",
    ["unavailable"],
    "The service is briefly unavailable. Retry after the number of seconds in Retry-After.",
  ],
];

const RATE_LIMITED = `HTTP/1.1 429 Too Many Requests
Retry-After: 1
RateLimit-Limit: 120
RateLimit-Remaining: 0
RateLimit-Reset: 60
Content-Type: application/json

{"error":{"code":"rate_limited","message":"Too many requests. Wait for the time in Retry-After, then retry."}}`;

const SETUP = ({ api }: Origins) =>
  `export SHOWBUG_TOKEN="sbp_..."   # from Settings → API tokens
export API="${api}/api/v1"`;

const WHOAMI = `curl -sS "$API/me" -H "Authorization: Bearer $SHOWBUG_TOKEN"`;

const WHOAMI_ANSWER = `{
  "user": { "id": "usr_…", "email": "dana@example.com", "name": "Dana", "pictureUrl": null },
  "orgs": [
    { "id": "org_…", "name": "Acme", "slug": "acme", "status": "active", "role": "admin" }
  ],
  "token": {
    "id": "tok_…",
    "name": "GitHub Actions deploy",
    "scopes": ["keys:write", "projects:write"],
    "expiresAt": "2026-12-28T10:15:00Z"
  }
}`;

const ORG_ID = `export ORG=$(curl -sS "$API/me" -H "Authorization: Bearer $SHOWBUG_TOKEN" | jq -r '.orgs[0].id')`;

const CREATE_PROJECT = `curl -sS "$API/orgs/$ORG/projects" \\
  -H "Authorization: Bearer $SHOWBUG_TOKEN" \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: $(uuidgen)" \\
  -d '{"name": "Marketing site", "allowedOrigins": ["https://www.example.com"]}'`;

const CREATE_PROJECT_ANSWER = `{
  "id": "prj_…",
  "name": "Marketing site",
  "slug": "marketing-site",
  "status": "active",
  "allowedOrigins": ["https://www.example.com"],
  "reviewRequired": false,
  "limits": {
    "max_session_seconds": 180,
    "max_sessions_per_hour": 30,
    "max_sessions_per_month": 1000,
    "max_sessions_per_ip_hour": 10
  },
  "createdAt": "2026-11-28T10:15:00Z",
  "updatedAt": "2026-11-28T10:15:00Z",
  "keys": [
    {
      "id": "key_…",
      "publicKey": "pk_…",
      "label": "Default",
      "status": "active",
      "createdAt": "2026-11-28T10:15:00Z",
      "revokedAt": null,
      "lastUsedAt": null
    }
  ]
}`;

const PROJECT_ID = `export PROJECT="prj_..."   # the id from the answer above`;

const ADD_ORIGIN = `curl -sS "$API/orgs/$ORG/projects/$PROJECT/origins" \\
  -H "Authorization: Bearer $SHOWBUG_TOKEN" \\
  -H "Content-Type: application/json" \\
  -d '{"origin": "https://staging.example.com"}'`;

const ADD_ORIGIN_ANSWER = `{ "origins": ["https://www.example.com", "https://staging.example.com"] }`;

const REMOVE_ORIGIN = `curl -sS -X DELETE -G "$API/orgs/$ORG/projects/$PROJECT/origins" \\
  -H "Authorization: Bearer $SHOWBUG_TOKEN" \\
  --data-urlencode "origin=https://staging.example.com"`;

const CREATE_KEY = `curl -sS "$API/orgs/$ORG/projects/$PROJECT/keys" \\
  -H "Authorization: Bearer $SHOWBUG_TOKEN" \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: $(uuidgen)" \\
  -d '{"label": "Production"}'`;

const CREATE_KEY_ANSWER = `{
  "id": "key_…",
  "publicKey": "pk_…",
  "label": "Production",
  "status": "active",
  "createdAt": "2026-11-28T10:15:00Z",
  "revokedAt": null,
  "lastUsedAt": null
}`;

const CREATE_WEBHOOK = `curl -sS "$API/orgs/$ORG/projects/$PROJECT/integrations/webhook" \\
  -H "Authorization: Bearer $SHOWBUG_TOKEN" \\
  -H "Content-Type: application/json" \\
  -H "Idempotency-Key: $(uuidgen)" \\
  -d '{"url": "https://hooks.example.com/showbug", "events": ["session.completed", "ticket.created"]}'`;

const CREATE_WEBHOOK_ANSWER = `{
  "destination": {
    "id": "dst_…",
    "kind": "webhook",
    "status": "active",
    "auth": "secret",
    "account": { "name": "hooks.example.com" },
    "config": {
      "url": "https://hooks.example.com/showbug",
      "events": ["session.completed", "ticket.created"]
    },
    "health": { "failures": 0, "openUntil": null, "lastError": null, "lastErrorAt": null, "lastOkAt": null },
    "previousSecretUntil": null,
    "createdAt": "2026-11-28T10:15:00Z",
    "updatedAt": "2026-11-28T10:15:00Z"
  },
  "secret": "whsec_…"
}`;

const SESSIONS_LOOP = `cursor=()
while :; do
  page=$(curl -sS -G "$API/orgs/$ORG/sessions" \\
    -H "Authorization: Bearer $SHOWBUG_TOKEN" \\
    --data-urlencode "limit=50" "\${cursor[@]}")
  echo "$page" | jq -r '.sessions[] | [.id, .startedAt, .status] | @tsv'
  next=$(echo "$page" | jq -r '.nextCursor // empty')
  [ -z "$next" ] && break
  cursor=(--data-urlencode "cursor=$next")
done`;

const DEAD_DELIVERIES = `curl -sS -G "$API/orgs/$ORG/projects/$PROJECT/integrations/deliveries" \\
  -H "Authorization: Bearer $SHOWBUG_TOKEN" \\
  --data-urlencode "status=dead" \\
  | jq '.deliveries[] | {id, event, attempts, lastCode, lastError}'`;

const RETRY = `export DELIVERY="dlv_..."   # an id from the list above

curl -sS -X POST "$API/orgs/$ORG/projects/$PROJECT/integrations/deliveries/$DELIVERY/retry" \\
  -H "Authorization: Bearer $SHOWBUG_TOKEN"`;

const RETRY_ANSWER = `{
  "id": "dlv_…",
  "destinationId": "dst_…",
  "kind": "webhook",
  "sessionId": "ses_…",
  "event": "ticket.created",
  "eventId": "evt_…",
  "status": "pending",
  "attempts": 0,
  "maxAttempts": 12,
  "nextAttemptAt": "2026-11-28T10:15:00Z",
  "lastError": "…",
  "lastCode": 502,
  "lastLatencyMs": 31,
  "externalId": null,
  "externalUrl": null,
  "createdAt": "2026-11-28T09:40:00Z",
  "updatedAt": "2026-11-28T10:15:00Z"
}`;

const ORG_PATH = "/orgs/{org_id}";
const PROJECT_PATH = `${ORG_PATH}/projects/{project_id}`;
const INTEGRATIONS_PATH = `${PROJECT_PATH}/integrations`;
const CONNECTIONS_PATH = `${ORG_PATH}/connections`;
const SESSION_PATH = `${ORG_PATH}/sessions/{session_id}`;

type Op = readonly [
  operation: string,
  method: string,
  path: string,
  scope: string,
  role: string,
  notes: string,
];

const GROUPS: readonly { title: string; ops: readonly Op[] }[] = [
  {
    title: "Account",
    ops: [
      [
        "getMe",
        "GET",
        "/me",
        "any",
        "any",
        "Works with any valid token. Returns the user, the token’s organisation and the token’s name, scopes and expiry.",
      ],
    ],
  },
  {
    title: "Organisation",
    ops: [
      ["getOrg", "GET", ORG_PATH, "org:read", "viewer", ""],
      ["renameOrg", "PATCH", ORG_PATH, "org:write", "admin", "Body: name."],
    ],
  },
  {
    title: "Members and invites",
    ops: [
      [
        "listMembers",
        "GET",
        `${ORG_PATH}/members`,
        "members:read",
        "viewer",
        "",
      ],
      [
        "changeMemberRole",
        "PATCH",
        `${ORG_PATH}/members/{user_id}`,
        "members:write",
        "admin",
        "Body: role. A token cannot make someone an owner or change an owner’s role.",
      ],
      [
        "removeMember",
        "DELETE",
        `${ORG_PATH}/members/{user_id}`,
        "members:write",
        "viewer",
        "Anyone may remove themselves; removing someone else needs admin. Also revokes that person’s tokens. Answers 204.",
      ],
      [
        "listInvites",
        "GET",
        `${ORG_PATH}/invites`,
        "members:read",
        "admin",
        "Pending invites.",
      ],
      [
        "createInvite",
        "POST",
        `${ORG_PATH}/invites`,
        "members:write",
        "admin",
        "Body: email, role. Idempotency-Key. The invite is emailed, and its link is in the answer once. A token cannot invite an owner. Answers 201.",
      ],
      [
        "resendInvite",
        "POST",
        `${ORG_PATH}/invites/{invite_id}/resend`,
        "members:write",
        "admin",
        "Makes a new invite for the same address and role, emails it and ends the old link. Subject to a send limit per address (429 rate_limited). Answers 201.",
      ],
      [
        "revokeInvite",
        "DELETE",
        `${ORG_PATH}/invites/{invite_id}`,
        "members:write",
        "admin",
        "Answers 204.",
      ],
    ],
  },
  {
    title: "Audit log",
    ops: [
      [
        "listAuditEvents",
        "GET",
        `${ORG_PATH}/audit`,
        "audit:read",
        "admin",
        "Paginated, newest first. Events a token caused have via set.",
      ],
    ],
  },
  {
    title: "Usage",
    ops: [
      [
        "getUsage",
        "GET",
        `${ORG_PATH}/usage`,
        "usage:read",
        "admin",
        "The plan and one month's usage (?period=YYYY-MM, UTC; default this month), per project and for the last six months. Informational: nothing is refused past the plan.",
      ],
    ],
  },
  {
    title: "Projects",
    ops: [
      [
        "listProjects",
        "GET",
        `${ORG_PATH}/projects`,
        "projects:read",
        "viewer",
        "",
      ],
      [
        "createProject",
        "POST",
        `${ORG_PATH}/projects`,
        "projects:write",
        "admin",
        "Body: name, allowedOrigins. Idempotency-Key. Also creates the first key, labelled Default. Answers 201.",
      ],
      [
        "getProject",
        "GET",
        PROJECT_PATH,
        "projects:read",
        "viewer",
        "Includes the project’s keys.",
      ],
      [
        "updateProject",
        "PATCH",
        PROJECT_PATH,
        "projects:write",
        "admin",
        "Send only what changes: name, allowedOrigins (replaces the whole list), reviewRequired, status (active or suspended), limits.",
      ],
    ],
  },
  {
    title: "Allowed origins",
    ops: [
      [
        "listAllowedOrigins",
        "GET",
        `${PROJECT_PATH}/origins`,
        "projects:read",
        "viewer",
        "",
      ],
      [
        "addAllowedOrigin",
        "POST",
        `${PROJECT_PATH}/origins`,
        "projects:write",
        "admin",
        "Body: origin. Adding one the project already has changes nothing.",
      ],
      [
        "removeAllowedOrigin",
        "DELETE",
        `${PROJECT_PATH}/origins?origin=`,
        "projects:write",
        "admin",
        "The origin is a query parameter. Removing one the project does not have changes nothing.",
      ],
    ],
  },
  {
    title: "SDK keys",
    ops: [
      [
        "listProjectKeys",
        "GET",
        `${PROJECT_PATH}/keys`,
        "keys:read",
        "viewer",
        "",
      ],
      [
        "getInstallSnippet",
        "GET",
        `${PROJECT_PATH}/install`,
        "keys:read",
        "viewer",
        "The script tag with the newest active key, as html and as a Next.js Script element. 409 no_active_key when there is none.",
      ],
      [
        "createProjectKey",
        "POST",
        `${PROJECT_PATH}/keys`,
        "keys:write",
        "admin",
        "Body: label. Idempotency-Key. Answers 201.",
      ],
      [
        "revokeProjectKey",
        "DELETE",
        `${PROJECT_PATH}/keys/{key_id}`,
        "keys:write",
        "admin",
        "Cannot be undone.",
      ],
    ],
  },
  {
    title: "Integrations",
    ops: [
      [
        "listConnections",
        "GET",
        CONNECTIONS_PATH,
        "integrations:read",
        "viewer",
        "The organisation’s Linear and GitHub connections, each with the projects that send through it, and the connection methods on offer. Secrets are never returned.",
      ],
      [
        "connectLinearApiKey",
        "POST",
        `${CONNECTIONS_PATH}/linear/api-key`,
        "integrations:write",
        "admin",
        "Body: apiKey. Idempotency-Key. Checked with Linear, then stored encrypted. Send a project’s reports to a team with createIntegration. Answers 201.",
      ],
      [
        "connectGithubToken",
        "POST",
        `${CONNECTIONS_PATH}/github/pat`,
        "integrations:write",
        "admin",
        "Body: token. Idempotency-Key. Checked with GitHub, then stored encrypted. Send a project’s reports to a repository with createIntegration. Answers 201.",
      ],
      [
        "startConnectionOAuth",
        "POST",
        `${CONNECTIONS_PATH}/{provider}/oauth`,
        "integrations:write",
        "admin",
        "provider is linear or github. Body: projectId (optional, where to return to). Returns a URL that a person opens to approve; the dashboard finishes the flow.",
      ],
      [
        "listConnectionOptions",
        "GET",
        `${CONNECTIONS_PATH}/{connection_id}/options`,
        "integrations:read",
        "admin",
        "Live from the provider: Linear teams, labels and projects (?team=), or GitHub repositories and labels (?repo=).",
      ],
      [
        "testConnection",
        "POST",
        `${CONNECTIONS_PATH}/{connection_id}/test`,
        "integrations:write",
        "admin",
        "Checks the credentials and keeps the answer (health.lastTest). Refused credentials make the connection error; a passing test makes it active again. A failure is in the answer, not an HTTP error.",
      ],
      [
        "disconnectConnection",
        "DELETE",
        `${CONNECTIONS_PATH}/{connection_id}`,
        "integrations:write",
        "admin",
        "Removes the connection and every project’s integration that sends through it, and cancels what they had queued. Answers 204.",
      ],
      [
        "listIntegrations",
        "GET",
        INTEGRATIONS_PATH,
        "integrations:read",
        "viewer",
        "The project’s destinations, each Linear or GitHub one with the connection it sends through, and the connection methods on offer. Secrets are never returned.",
      ],
      [
        "createIntegration",
        "POST",
        INTEGRATIONS_PATH,
        "integrations:write",
        "admin",
        "Body: kind (linear or github), connectionId, then teamId, teamName, labelIds, linearProjectId (Linear) or repo, repoId, labels (GitHub). Idempotency-Key. Active at once when the team or repository is given. Answers 201.",
      ],
      [
        "createWebhook",
        "POST",
        `${INTEGRATIONS_PATH}/webhook`,
        "integrations:write",
        "admin",
        "Body: url, events. Idempotency-Key. The signing secret is in the answer once. Answers 201.",
      ],
      [
        "createSlackIntegration",
        "POST",
        `${INTEGRATIONS_PATH}/slack`,
        "integrations:write",
        "admin",
        "Body: url (a Slack incoming-webhook URL on hooks.slack.com), minSeverity (any or high). The URL is sealed and never returned. A report below minSeverity is skipped, not failed. Answers 201.",
      ],
      [
        "updateIntegration",
        "PATCH",
        `${INTEGRATIONS_PATH}/{destination_id}`,
        "integrations:write",
        "admin",
        "Send only what changes. The fields depend on the kind: team and labels (Linear), repository and labels (GitHub), url and events (webhook), and status (active or paused). A paused destination holds its reports until it is resumed.",
      ],
      [
        "testIntegration",
        "POST",
        `${INTEGRATIONS_PATH}/{destination_id}/test`,
        "integrations:write",
        "admin",
        "A webhook gets a signed ping; Linear and GitHub are checked with the connection’s credentials. The answer is kept on the integration (health.lastTest). A failure is in the answer, not an HTTP error.",
      ],
      [
        "rotateWebhookSecret",
        "POST",
        `${INTEGRATIONS_PATH}/{destination_id}/rotate-secret`,
        "integrations:write",
        "admin",
        "The new secret is in the answer once. The old one keeps signing for 24 hours.",
      ],
      [
        "removeIntegration",
        "DELETE",
        `${INTEGRATIONS_PATH}/{destination_id}`,
        "integrations:write",
        "admin",
        "Cancels pending deliveries. The connection it sent through stays. Answers 204.",
      ],
    ],
  },
  {
    title: "Deliveries",
    ops: [
      [
        "listDeliveries",
        "GET",
        `${INTEGRATIONS_PATH}/deliveries`,
        "integrations:read",
        "viewer",
        "Paginated, newest first. Filters: status, destination, session.",
      ],
      [
        "retryDelivery",
        "POST",
        `${INTEGRATIONS_PATH}/deliveries/{delivery_id}/retry`,
        "integrations:write",
        "admin",
        "Only for a dead or pending delivery; any other is not_found.",
      ],
    ],
  },
  {
    title: "Sessions",
    ops: [
      [
        "listSessions",
        "GET",
        `${ORG_PATH}/sessions`,
        "sessions:read",
        "viewer",
        "Paginated, newest first (order=asc for oldest first). Filters: project, status (active, ended or abandoned), triage (new, triaged, in_progress, resolved, ignored, or open for the first three), assignee (me, none or a user id), priority (urgent, high, medium, low or none), from and to (ISO 8601 times), q (text in the page, summary, reporter or session id), and exact matches on browser, os, device, release, environment, page, user and account. The first page also carries total, counted up to 1,000, and totalCapped.",
      ],
      [
        "getSessionTriageCounts",
        "GET",
        `${ORG_PATH}/sessions/counts`,
        "sessions:read",
        "viewer",
        "new (sessions still new) and mine (open sessions assigned to the caller), each counted up to 1,000, and capped.",
      ],
      [
        "updateSession",
        "PATCH",
        SESSION_PATH,
        "sessions:write",
        "member",
        "Body: any of triage, assigneeId (a member, or null) and priority (or null). Each real change is audited (session.triaged, session.assigned, session.prioritized).",
      ],
      [
        "bulkUpdateSessions",
        "POST",
        `${ORG_PATH}/sessions/bulk`,
        "sessions:write",
        "member",
        "Body: ids (1 to 100) and the fields of updateSession. Answers updated, unchanged and missing (ids not in the organisation).",
      ],
      [
        "listSessionFacets",
        "GET",
        `${ORG_PATH}/sessions/facets`,
        "sessions:read",
        "viewer",
        "The most common browser, os, device, release, environment, host, page, user and account values among the sessions of the last days (1 to 90, default 14), with project to narrow it.",
      ],
      [
        "getSession",
        "GET",
        SESSION_PATH,
        "sessions:read",
        "viewer",
        "Adds mediaChunks and replaySegments, the amount of video and replay stored.",
      ],
      [
        "getSessionEvents",
        "GET",
        `${SESSION_PATH}/events`,
        "sessions:read",
        "viewer",
        "The page replay events (rrweb). Large; meant for a player.",
      ],
      [
        "getSessionMedia",
        "GET",
        `${SESSION_PATH}/media`,
        "sessions:read",
        "viewer",
        "The screen recording as one video stream. Supports byte ranges.",
      ],
      [
        "retrySessionTickets",
        "POST",
        `${SESSION_PATH}/ticket/retry`,
        "integrations:write",
        "admin",
        "Queues the session’s dead deliveries again, and a first delivery to each active or paused integration it was never sent to. Answers ticketStatus and queued.",
      ],
    ],
  },
  {
    title: "Saved views",
    ops: [
      [
        "listSavedViews",
        "GET",
        `${ORG_PATH}/views`,
        "sessions:read",
        "viewer",
        "The caller’s own views, then the ones others shared with the organisation.",
      ],
      [
        "createSavedView",
        "POST",
        `${ORG_PATH}/views`,
        "sessions:write",
        "member",
        "Body: name (up to 60 characters), filter (the listSessions filters, range 1, 7 or 30 days instead of from and to) and shared. Up to 30 views a person and 30 shared. Answers 201.",
      ],
      [
        "updateSavedView",
        "PATCH",
        `${ORG_PATH}/views/{view_id}`,
        "sessions:write",
        "member",
        "Body: any of name, filter and shared. Only its owner; an admin may also stop sharing someone else’s.",
      ],
      [
        "deleteSavedView",
        "DELETE",
        `${ORG_PATH}/views/{view_id}`,
        "sessions:write",
        "member",
        "Its owner, or an admin for a shared one. Answers 204.",
      ],
    ],
  },
  {
    title: "Comments",
    ops: [
      [
        "listSessionComments",
        "GET",
        `${SESSION_PATH}/comments`,
        "comments:read",
        "viewer",
        "Oldest first, at most 500. atMs is the moment of the recording a comment is pinned to, or null.",
      ],
      [
        "createSessionComment",
        "POST",
        `${SESSION_PATH}/comments`,
        "comments:write",
        "member",
        "Body: body (1 to 4,000 characters), atMs (0 to 3,600,000, or null), mentions (up to 20 member user ids, who are emailed). Answers 201.",
      ],
      [
        "updateSessionComment",
        "PATCH",
        `${SESSION_PATH}/comments/{comment_id}`,
        "comments:write",
        "member",
        "The author only. Body: body, mentions. Only members newly mentioned are emailed.",
      ],
      [
        "deleteSessionComment",
        "DELETE",
        `${SESSION_PATH}/comments/{comment_id}`,
        "comments:write",
        "member",
        "The author, or an admin signed in at a browser. Answers 204.",
      ],
    ],
  },
  {
    title: "Insights and notifications",
    ops: [
      [
        "getOrgStats",
        "GET",
        `${ORG_PATH}/stats`,
        "sessions:read",
        "viewer",
        "Reports per day by severity, totals, top pages and failing requests over days (1 to 90, default 14), with project to narrow it. delivery is null for a token without integrations:read.",
      ],
      [
        "getNotificationPreferences",
        "GET",
        `${ORG_PATH}/notifications/preferences`,
        "notifications:read",
        "viewer",
        "The signed-in member’s own email switches: newReport, highSeverity, failingDeliveries, mentions.",
      ],
      [
        "updateNotificationPreferences",
        "PUT",
        `${ORG_PATH}/notifications/preferences`,
        "notifications:write",
        "viewer",
        "Body: one or more of the four switches, each true or false. Answers the switches as they now are.",
      ],
    ],
  },
];

const SESSION_ONLY = [
  [
    "createOrg",
    "POST",
    "/orgs",
    "Creates an organisation; the caller becomes its first owner.",
  ],
  [
    "listApiTokens",
    "GET",
    `${ORG_PATH}/tokens`,
    "Lists the organisation’s tokens, and the scopes a new one can have.",
  ],
  [
    "createApiToken",
    "POST",
    `${ORG_PATH}/tokens`,
    "Body: name, scopes, expiresInDays (1 to 365, default 30). The token is in the answer once. Answers 201.",
  ],
  [
    "revokeApiToken",
    "DELETE",
    `${ORG_PATH}/tokens/{token_id}`,
    "Revoking a token that is already revoked changes nothing.",
  ],
  [
    "deleteSession",
    "DELETE",
    SESSION_PATH,
    "Admins and owners. Deletes the recording, replay, transcript and ticket log for good; tickets already made in Linear or GitHub stay. Answers 204.",
  ],
] as const;

export default function RestApiPage() {
  return (
    <DocPage href="/docs/rest-api" toc={TOC}>
      <p>
        Everything the dashboard does is also a JSON endpoint. This page covers
        what every endpoint has in common, then examples, then the list of
        endpoints. The <A href="#openapi">OpenAPI document</A> has the full
        request and response schemas.
      </p>

      <Section id="base" title="Base URLs">
        <RefTable
          head={["Environment", "API", "Dashboard"]}
          rows={ENVIRONMENTS.map(([name, api, app]) => [
            name,
            <C key="a">{api}</C>,
            <C key="d">{app}</C>,
          ])}
        />
        <p>
          Every path on this page starts with <C>/api/v1</C>. The project list
          in this environment, for example, is{" "}
          <WithOrigins>
            {({ api }) => <C>{`${api}/api/v1/orgs/{org_id}/projects`}</C>}
          </WithOrigins>
          . The examples on this page use this environment’s API. Use HTTPS
          only.
        </p>
        <p>
          Each environment has its own organisations, tokens and data. A token
          works only in the environment where it was created.
        </p>
        <p>
          Requests and answers are JSON. A request with a body needs{" "}
          <C>Content-Type: application/json</C> and may be up to 16 KB. Ids are
          opaque strings such as <C>prj_…</C>, and timestamps are ISO 8601 in
          UTC.
        </p>
      </Section>

      <Section id="auth" title="Authentication">
        <p>
          Send an <A href="/docs/api-tokens">API token</A> in the{" "}
          <C>Authorization</C> header of every request:
        </p>
        <CodeBlock code="Authorization: Bearer sbp_..." />
        <Ul>
          <li>
            A missing, malformed, unknown, expired or revoked token gets{" "}
            <C>401 unauthenticated</C>. The answer is the same in every case.
          </li>
          <li>
            A token belongs to one organisation. <C>GET /me</C> returns it, so
            it is the quickest way to check a token and to find the{" "}
            <C>{"{org_id}"}</C> the other paths need.
          </li>
          <li>
            A token can do what its scopes allow and what its creator’s role
            allows, up to admin. See{" "}
            <A href="/docs/api-tokens#scopes">Scopes</A>.
          </li>
        </Ul>
        <p>
          Do not send a token from a web page. Anyone who opens the page could
          read it.
        </p>
      </Section>

      <Section id="errors" title="Errors">
        <p>A failed request answers with a status and a JSON body:</p>
        <CodeBlock code={ERROR} />
        <p>
          Branch on <C>code</C>: it is a stable snake_case word. <C>message</C>{" "}
          is a fixed sentence for people and logs. It may be reworded, and it
          never repeats what you sent. For a code you do not know, fall back to
          the HTTP status.
        </p>
        <RefTable
          head={["Status", "Code", "What it means and what to do"]}
          rows={ERRORS.map(([status, codes, meaning], i) => [
            status,
            <Codes key={i} list={codes} />,
            meaning,
          ])}
        />
        <p>
          The widget’s own endpoints, <C>/api/v1/sessions</C> and{" "}
          <C>/api/v1/storage</C>, are used by the SDK in your visitors’
          browsers. They are a different API and keep a simpler error body,{" "}
          <C>{'{"error": "<code>"}'}</C>.
        </p>
      </Section>

      <Section id="pagination" title="Pagination">
        <p>
          Lists that can grow without limit use cursors. They come back newest
          first.
        </p>
        <RefTable
          head={["Endpoint", "Default limit", "Maximum limit"]}
          rows={[
            [<C key="e">listSessions</C>, "200", "200"],
            [<C key="e">listAuditEvents</C>, "100", "200"],
            [<C key="e">listDeliveries</C>, "100", "200"],
          ]}
        />
        <Ul>
          <li>
            Send <C>limit</C> to choose the page size, from 1 up to the maximum.
            A value outside the range is a <C>422</C> error.
          </li>
          <li>
            The answer has a <C>nextCursor</C> next to the list. Send it back as{" "}
            <C>cursor</C> to get the next page, with the same filters. It is{" "}
            <C>null</C> on the last page.
          </li>
          <li>
            A cursor is opaque: do not build or read one. One the API did not
            issue is <C>422 invalid_cursor</C>; start again without it.
          </li>
        </Ul>
        <p>
          The other lists, such as projects, keys, members, invites and
          integrations, are small and come back in one answer. See the{" "}
          <A href="#examples">examples</A> for a loop that walks every page.
        </p>
      </Section>

      <Section id="idempotency" title="Idempotency">
        <p>
          If a create times out, you cannot tell whether it worked, and sending
          it again can make a duplicate. Send an <C>Idempotency-Key</C> header
          with the create instead. A retry with the same key gives you the first
          answer rather than a second resource.
        </p>
        <RefTable
          head={["If you send", "You get"]}
          rows={[
            [
              "The same key and the same request",
              <>
                The first answer again, with the header{" "}
                <C>Idempotent-Replayed: true</C>. Nothing is created twice.
              </>,
            ],
            [
              "The same key and a different request",
              <>
                <C>422 idempotency_key_reused</C>
              </>,
            ],
            [
              "The same key while the first request is still running",
              <>
                <C>409 idempotency_in_progress</C>. Send it again after a
                second.
              </>,
            ],
            [
              "The same key after a request that failed",
              "The request runs again. A failed request leaves no record.",
            ],
          ]}
        />
        <Ul>
          <li>
            The key is 1 to 128 characters from <C>A-Z a-z 0-9 . _ : -</C>. A
            UUID works. Anything else is <C>422 invalid_idempotency_key</C>.
          </li>
          <li>
            Make one key for each create and reuse it only when you retry that
            create. Two requests are the same when the method, the path and the
            JSON body match.
          </li>
          <li>
            Records are kept for 24 hours. These creates accept the header:{" "}
            <C>createProject</C>, <C>createProjectKey</C>, <C>createInvite</C>,{" "}
            <C>createWebhook</C>, <C>connectLinearApiKey</C> and{" "}
            <C>connectGithubToken</C>.
          </li>
          <li>
            A one-time secret, such as the invite link or a webhook’s signing
            secret, is never stored. A replay leaves it out. If you lost it,
            invite the address again, or rotate the webhook secret.
          </li>
        </Ul>
      </Section>

      <Section id="rate-limits" title="Rate limits">
        <p>
          Each token may make 120 requests a minute, and answers to a token
          carry <C>RateLimit-Limit</C>, <C>RateLimit-Remaining</C> and{" "}
          <C>RateLimit-Reset</C>. See{" "}
          <A href="/docs/api-tokens#rate-limits">API tokens</A> for what each
          one means. Over the limit, the request is not processed:
        </p>
        <CodeBlock code={RATE_LIMITED} />
        <Ul>
          <li>
            Wait the number of seconds in Retry-After, then send it again.
          </li>
          <li>
            In a bulk job, watch <C>RateLimit-Remaining</C> and slow down before
            it reaches 0, rather than retrying after errors.
          </li>
          <li>
            Give each integration its own token. The limit is per token, so one
            busy job does not slow the others.
          </li>
        </Ul>
      </Section>

      <Section id="openapi" title="OpenAPI">
        <OriginCode code={({ api }) => `curl ${api}/api/v1/openapi.json`} />
        <Ul>
          <li>
            The document is OpenAPI 3.1. It is public, so it needs no token, and
            it can be cached.
          </li>
          <li>
            Every operation has an <C>operationId</C>, a summary, examples, the
            shared error responses, and the scope and role it needs, in{" "}
            <C>x-required-scope</C> and <C>x-required-role</C>.
          </li>
          <li>
            Use it to generate a client, or give it to an AI agent. If this page
            and the document disagree, the document is right.
          </li>
          <li>
            The <A href="/docs/cli">CLI</A> and the{" "}
            <A href="/docs/mcp">MCP server</A> follow the same operations. An
            MCP tool is named after the <C>operationId</C> in snake_case:{" "}
            <C>listProjects</C> is <C>list_projects</C>.
          </li>
        </Ul>
      </Section>

      <Section id="examples" title="Examples">
        <p>
          These examples use <C>curl</C> and <C>jq</C>. Set your token and the
          base URL once:
        </p>
        <OriginCode code={SETUP} />

        <H3>Who am I</H3>
        <CodeBlock code={WHOAMI} />
        <CodeBlock code={WHOAMI_ANSWER} />
        <p>Keep the organisation’s id for the rest of the examples:</p>
        <CodeBlock code={ORG_ID} />

        <H3>Create a project</H3>
        <p>
          The project comes with one key, labelled Default. The{" "}
          <C>Idempotency-Key</C> makes a retry safe. <C>$(uuidgen)</C> makes a
          new key each time the command runs, so in a script make the key once
          and reuse it when you retry.
        </p>
        <CodeBlock code={CREATE_PROJECT} />
        <CodeBlock code={CREATE_PROJECT_ANSWER} />
        <CodeBlock code={PROJECT_ID} />

        <H3>Add an allowed origin</H3>
        <p>
          An origin is a scheme and host with an optional port and no path, such
          as <C>https://app.example.com</C>. The rules are the ones in{" "}
          <A href="/docs/api-keys#origins">API keys and security</A>, and a
          project holds up to 50. Adding one it already has changes nothing.
        </p>
        <CodeBlock code={ADD_ORIGIN} />
        <CodeBlock code={ADD_ORIGIN_ANSWER} />
        <p>
          To remove one, send <C>DELETE</C> with the origin in the query string.
          Changes to origins and keys take up to 30 seconds to apply.
        </p>
        <CodeBlock code={REMOVE_ORIGIN} />

        <H3>Create an SDK key</H3>
        <p>
          The <C>publicKey</C> goes in the script tag on your page (see{" "}
          <A href="/docs/install">Install</A>). It is not a secret. A project
          holds up to 10 active keys, so you can{" "}
          <A href="/docs/api-keys#rotate">rotate</A> without downtime: create
          the new key, deploy it, then revoke the old one with{" "}
          <C>{"DELETE /orgs/{org_id}/projects/{project_id}/keys/{key_id}"}</C>.
        </p>
        <CodeBlock code={CREATE_KEY} />
        <CodeBlock code={CREATE_KEY_ANSWER} />

        <H3>Create a webhook</H3>
        <p>
          The URL must use https. <C>events</C> is optional and defaults to both
          events, <C>session.completed</C> and <C>ticket.created</C>. The
          signing secret is in this answer once, so store it now.
        </p>
        <CodeBlock code={CREATE_WEBHOOK} />
        <CodeBlock code={CREATE_WEBHOOK_ANSWER} />
        <p>
          Each delivery is a <C>POST</C> of JSON. Check it before you trust it:
        </p>
        <Ul>
          <li>
            <C>Showbug-Signature</C> is <C>{"t=<unix time>,v1=<hex>"}</C>. The
            hex is the HMAC-SHA256, keyed with the secret, of the timestamp, a
            dot and the raw request body.
          </li>
          <li>
            Reject a timestamp more than 5 minutes old, and compare the
            signatures in constant time.
          </li>
          <li>
            Ignore an event you have seen. <C>Showbug-Event-Id</C> is the same
            on every retry of one event.
          </li>
          <li>
            For 24 hours after <C>rotateWebhookSecret</C>, the header carries
            two <C>v1=</C> values. Accept either.
          </li>
        </Ul>

        <H3>Page through sessions</H3>
        <p>
          This prints every session, newest first, 50 at a time. It follows{" "}
          <C>nextCursor</C> until it is <C>null</C>. Add{" "}
          <C>--data-urlencode &quot;project=prj_...&quot;</C> to read one
          project’s sessions.
        </p>
        <CodeBlock code={SESSIONS_LOOP} />

        <H3>List failed deliveries and retry one</H3>
        <p>
          A delivery that has used all its attempts has the status <C>dead</C>.
          The other statuses are <C>pending</C>, <C>running</C>,{" "}
          <C>succeeded</C> and <C>cancelled</C>.
        </p>
        <CodeBlock code={DEAD_DELIVERIES} />
        <p>
          Retrying queues the delivery again at once, with its attempts reset:
        </p>
        <CodeBlock code={RETRY} />
        <CodeBlock code={RETRY_ANSWER} />
      </Section>

      <Section id="reference" title="Endpoint reference">
        <p>
          Paths start with <C>/api/v1</C>. A call needs the{" "}
          <strong>scope</strong> for a token, and the token’s creator needs at
          least the <strong>role</strong>. Tokens act as admin at most, so
          nothing that needs an owner is open to them. Creates marked
          Idempotency-Key accept that header. See{" "}
          <A href="/docs/api-tokens#scopes">Scopes</A>.
        </p>
        {GROUPS.map(({ title, ops }) => (
          <div key={title} className="space-y-3">
            <H3>{title}</H3>
            <RefTable
              head={["Operation", "Request", "Scope", "Role", "Notes"]}
              rows={ops.map(([operation, method, path, scope, role, notes]) => [
                <C key="o">{operation}</C>,
                <C key="r">{`${method} ${path}`}</C>,
                scope === "any" ? "Any token" : <C key="s">{scope}</C>,
                role === "any" ? "Any" : role,
                notes,
              ])}
            />
          </div>
        ))}

        <div className="space-y-3">
          <H3>Signed-in people only</H3>
          <p>
            No token can call these. They answer <C>403 session_required</C>.
            Creating an organisation is not open to a token because a token
            belongs to one organisation and cannot make another.
          </p>
          <RefTable
            head={["Operation", "Request", "Notes"]}
            rows={SESSION_ONLY.map(([operation, method, path, notes]) => [
              <C key="o">{operation}</C>,
              <C key="r">{`${method} ${path}`}</C>,
              notes,
            ])}
          />
        </div>
        <p>
          Signing in, accepting an invite, the Linear and GitHub sign-in
          callbacks and GitHub’s webhook are browser or provider flows. They are
          not part of this API.
        </p>
      </Section>
    </DocPage>
  );
}
