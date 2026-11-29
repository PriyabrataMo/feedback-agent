export type DestinationKind = "linear" | "github" | "webhook" | "slack";
export type ConnectionKind = "linear" | "github";
export type Auth = "oauth" | "api_key" | "app" | "pat" | "secret";

/** How the last test of a connection or a destination went. */
export type TestOutcome = {
  /** What a destination's test reached: its repository or Linear team. */
  target?: string | null;
  at: string;
  ok: boolean;
  code: number | null;
  latencyMs: number;
  error: string | null;
};

/** An organisation's connection to a Linear workspace or a GitHub account: connected once, used by many projects. */
export type Connection = {
  id: string;
  kind: ConnectionKind;
  auth: Exclude<Auth, "secret">;
  /** `error`: the provider refused the credentials, so everything sending through it has stopped. */
  status: "active" | "error";
  account: { id?: string; name?: string };
  health: {
    lastError: string | null;
    lastErrorAt: string | null;
    lastOkAt: string | null;
    lastTest: TestOutcome | null;
  };
  /** The projects whose destinations send through it (only in the organisation's list). */
  usedBy?: { projectId: string; projectName: string; destinationId: string }[];
  createdAt: string;
  updatedAt: string | null;
};

export type Destination = {
  id: string;
  kind: DestinationKind;
  status: "setup" | "active" | "paused" | "error";
  auth: Auth;
  account: { id?: string; name?: string };
  /** What a Linear or GitHub destination sends through; null for a webhook. */
  connection: Omit<Connection, "usedBy"> | null;
  config: {
    team_id?: string;
    team_name?: string;
    label_ids?: string[];
    linear_project_id?: string | null;
    installation_id?: string;
    repo?: string;
    repo_id?: string | null;
    labels?: string[];
    url?: string;
    events?: string[];
    /** Slack: "high" posts only high and critical reports. */
    min_severity?: "any" | "high";
  };
  health: {
    failures: number;
    openUntil: string | null;
    lastError: string | null;
    lastErrorAt: string | null;
    lastOkAt: string | null;
    lastTest: TestOutcome | null;
  };
  previousSecretUntil: string | null;
  createdAt: string;
  updatedAt: string | null;
};

export type Providers = {
  linear: { oauth: boolean; apiKey: boolean };
  github: { app: boolean; pat: boolean };
  webhook: { events: string[] };
};

export type Delivery = {
  id: string;
  destinationId: string;
  kind: DestinationKind;
  sessionId: string;
  event: string;
  eventId: string;
  status: "pending" | "running" | "succeeded" | "dead" | "cancelled";
  attempts: number;
  maxAttempts: number;
  nextAttemptAt: string | null;
  lastError: string | null;
  lastCode: number | null;
  lastLatencyMs: number | null;
  externalId: string | null;
  externalUrl: string | null;
  createdAt: string;
  updatedAt: string | null;
  /** A test event made from the dashboard, not a report. */
  test: boolean;
  /** Made by "Send test issue": the issue it opened, then closed. */
  testIssue?: boolean;
  /** What the session is called; null for a test or a session with no summary. */
  sessionTitle: string | null;
};

export type Option = {
  id: string;
  name?: string;
  key?: string;
  fullName?: string;
};

export type Options = {
  teams?: Option[];
  labels?: Option[];
  projects?: Option[];
  repos?: Option[];
};

export const KIND_LABEL: Record<DestinationKind, string> = {
  linear: "Linear",
  github: "GitHub Issues",
  webhook: "Webhook",
  slack: "Slack",
};

/** The provider's own name, for a connection (GitHub Issues is what a destination does with it). */
export const PROVIDER_LABEL: Record<ConnectionKind, string> = {
  linear: "Linear",
  github: "GitHub",
};

export const AUTH_LABEL: Record<Auth, string> = {
  oauth: "OAuth",
  api_key: "API key",
  app: "GitHub App",
  pat: "Token",
  secret: "Signed",
};
