/** Shapes of the dashboard API (apps/api, /api/v1) and the words shown for its error codes. */
import type { Session, SessionDetail } from "./api";
import type { SessionFilter } from "./sessions-filter";
import type { Priority, Triage } from "./triage";

export type { Session, SessionDetail };

export const ROLES = ["viewer", "member", "admin", "owner"] as const;
export type Role = (typeof ROLES)[number];

export const atLeast = (role: Role, needed: Role) =>
  ROLES.indexOf(role) >= ROLES.indexOf(needed);

export type User = {
  id: string;
  email: string;
  name: string | null;
  pictureUrl: string | null;
};

export type OrgSummary = {
  id: string;
  name: string;
  slug: string;
  status: "active" | "suspended";
  role: Role;
};

export type Me = { user: User; orgs: OrgSummary[] };

export type Org = OrgSummary & { createdAt: string };

/** A terminal's request to sign in through the browser, as the approval page (`/device`) shows it. */
export type DeviceRequest = {
  /** `ABCD-EFGH`: what the terminal shows, so a person can check it is theirs. */
  userCode: string;
  clientName: string | null;
  scopes: { name: string; description: string }[];
  expiresInDays: number;
  expiresAt: string;
  status: "pending" | "approved" | "denied";
  /** Only the organisations where this person is an owner or admin: the ones they may approve for. */
  orgs: { id: string; name: string; role: Role }[];
};

export type Member = {
  userId: string;
  role: Role;
  email: string;
  name: string | null;
  pictureUrl: string | null;
  joinedAt: string;
};

export type Invite = {
  id: string;
  email: string;
  role: Role;
  status: string;
  /** The email: queued, then sent or failed. null for an invite made before Showbug sent email. */
  emailStatus: "queued" | "sent" | "failed" | null;
  createdAt: string;
  expiresAt: string;
};

export type CreatedInvite = Invite & { token: string; url: string };

export type InvitePreview = {
  orgId: string;
  orgName: string;
  email: string;
  role: Role;
  expiresAt: string;
};

export type Limits = {
  max_session_seconds: number;
  max_sessions_per_hour: number;
  max_sessions_per_month: number;
  max_sessions_per_ip_hour: number;
};

export type Project = {
  id: string;
  name: string;
  slug: string;
  status: "active" | "suspended";
  allowedOrigins: string[];
  reviewRequired: boolean;
  limits: Limits;
  createdAt: string;
  updatedAt: string | null;
};

export type ProjectKey = {
  id: string;
  publicKey: string;
  label: string | null;
  status: "active" | "revoked";
  createdAt: string;
  revokedAt: string | null;
  lastUsedAt: string | null;
};

export type CreatedProject = Project & { keys: ProjectKey[] };

export type AuditEvent = {
  id: string;
  actor: { type: string; id: string } | null;
  action: string;
  target: Record<string, string> | null;
  meta: Record<string, unknown> | null;
  projectId: string | null;
  at: string;
};

/** A named filter of the sessions list, one person's or shared with the organisation (app/tenancy/views.py). */
export type SavedView = {
  id: string;
  name: string;
  shared: boolean;
  filter: SessionFilter;
  ownerId: string;
  ownerName: string | null;
  mine: boolean;
  createdAt: string;
  updatedAt: string;
};

/** What a triage change sends: only what changes, `null` clears the assignee or the priority. */
export type TriagePatch = {
  triage?: Triage;
  assigneeId?: string | null;
  priority?: Priority | null;
};

export type TriageCounts = { new: number; mine: number; capped: boolean };

export type BulkUpdated = {
  updated: number;
  unchanged: number;
  missing: string[];
};

const MESSAGES: Record<string, string> = {
  unauthenticated: "Your session has ended. Sign in again.",
  forbidden: "Your role in this organisation does not allow that.",
  owner_required: "Only an owner can do that.",
  org_suspended: "This organisation is suspended. Contact support.",
  not_found: "That no longer exists, or you do not have access to it.",
  invalid: "Check the values and try again.",
  invalid_email: "Enter a valid email address.",
  invalid_role: "Choose a valid role.",
  invalid_origins:
    "Each origin must look like https://app.example.com: scheme and host, no path.",
  invalid_limits: "A limit is outside the range the platform allows.",
  invalid_status: "That status is not valid.",
  already_member: "That person is already a member.",
  invite_email_mismatch:
    "This invite was sent to a different email address. Sign in with that account.",
  last_owner:
    "An organisation needs at least one owner. Make someone else an owner first.",
  slug_taken: "That name is taken. Try another.",
  org_limit:
    "You have reached the number of organisations one account can own.",
  project_limit: "This organisation has reached its project limit.",
  key_limit:
    "This project has reached its limit of active keys. Revoke one first.",
  invite_limit: "Too many invites are pending. Revoke one first.",
  member_limit: "This organisation has reached its member limit.",
  account_disabled: "This account is disabled. Contact support.",
  account_conflict:
    "This Google account does not match the one linked to that email. Contact support.",
  google_email_unverified: "Google has not verified that email address.",
  google_not_configured: "Google sign-in is not configured on this server.",
  google_unavailable:
    "Google sign-in is unavailable right now. Try again shortly.",
  rate_limited: "Too many requests. Wait a moment and try again.",
  invalid_credentials: "That email or password is not right.",
  busy: "The server is busy. Try again in a moment.",
  oauth_state:
    "The sign-in attempt expired or was opened in another browser. Try again.",
  oauth_denied: "Sign-in was cancelled.",
  invalid_retention:
    "Retention must be 10, 15, 30, 45, 60 or 90 days. For longer, contact support.",
  confirmation_mismatch:
    "That is not the organisation's slug. Type it exactly as shown.",
  oauth_exchange: "Google did not complete the sign-in. Try again.",
  api_unreachable: "The Showbug API could not be reached. Try again shortly.",
  invalid_triage: "Choose a valid triage state.",
  invalid_assignee: "Choose a member of this organisation.",
  invalid_priority: "Choose a valid priority.",
  invalid_ids: "Choose between 1 and 100 sessions.",
  invalid_view: "That filter cannot be saved. Change it and try again.",
  invalid_view_name: "Give the view a name of up to 60 characters.",
  view_limit:
    "You have reached the number of saved views. Delete one to make room.",
  view_owner_only: "Only the person who made this view can change it.",
  invalid_comment: "A comment must be 1 to 4,000 characters.",
  invalid_time: "That moment is not in the recording.",
  invalid_mentions:
    "Mention at most 20 people, each a member of this organisation.",
  invalid_preferences: "Those notification settings are not valid.",
  invalid_slack_url:
    "Paste a Slack incoming webhook URL: it starts with https://hooks.slack.com/services/.",
  invalid_min_severity: "Choose every report or only high and critical ones.",
  storage_unavailable:
    "The recordings could not be reached, so nothing was deleted. Try again shortly.",
  // Approving a terminal's sign-in (/device)
  expired_token:
    "This sign-in code has expired. Run the login again in your terminal.",
  already_decided: "This sign-in request was already approved or denied.",
  invalid_org: "Choose an organisation you own or administer.",
  token_limit:
    "This organisation has reached its limit of active API tokens. Revoke one in Settings → API tokens, then approve again.",
};

export const messageFor = (code: string) =>
  MESSAGES[code] ?? "Something went wrong. Try again.";

/** A wait in words, rounded up: "42 seconds", "42 minutes", "3 hours". */
export function waitInWords(seconds: number): string {
  const s = Math.max(1, Math.ceil(seconds));
  const unit = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
  if (s < 60) return unit(s, "second");
  const minutes = Math.ceil(s / 60);
  if (minutes < 120) return unit(minutes, "minute");
  return unit(Math.ceil(minutes / 60), "hour");
}

/**
 * The message for an API error. A rate limit says how long to wait when the API said so (its Retry-After):
 * the invite limits run up to an hour, which "wait a moment" does not cover.
 */
export function errorMessage(code: string, retryAfter?: number | null): string {
  if (code === "rate_limited" && retryAfter && retryAfter > 0)
    return `Too many requests. Try again in ${waitInWords(retryAfter)}.`;
  return messageFor(code);
}

/** Only same-site paths are followed after sign-in, so a crafted link cannot bounce a user elsewhere. */
export function safeNext(value: unknown, fallback = "/dashboard"): string {
  // URL parsers drop tabs and newlines and read a backslash as "/", so "/\t/evil.example" would leave the site.
  if (typeof value !== "string" || !/^\/(?!\/)[^\u0000-\u001f\\]*$/.test(value))
    return fallback;
  return value;
}
