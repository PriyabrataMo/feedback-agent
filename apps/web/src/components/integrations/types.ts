export type DestinationKind = "linear" | "github" | "webhook";

export type Destination = {
  id: string;
  kind: DestinationKind;
  status: "setup" | "active" | "paused" | "error";
  auth: "oauth" | "api_key" | "app" | "pat" | "secret";
  account: { id?: string; name?: string };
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
  };
  health: {
    failures: number;
    openUntil: string | null;
    lastError: string | null;
    lastErrorAt: string | null;
    lastOkAt: string | null;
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
  /** A test event made from the dashboard, not a report. */
  test: boolean;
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
};
