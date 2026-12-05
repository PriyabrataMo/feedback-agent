/**
 * The Insights reads (`GET /orgs/{org}/stats`, `GET /orgs/{org}/sessions/facets`), the comments on a session and
 * each member's notification switches, as the API answers them.
 */

import { filterHref } from "./sessions-filter";

export const SEVERITIES = ["critical", "high", "medium", "low"] as const;
export type Severity = (typeof SEVERITIES)[number];

export const SEVERITY_LABEL: Record<Severity | "unknown", string> = {
  critical: "Critical",
  high: "High",
  medium: "Medium",
  low: "Low",
  unknown: "Not rated",
};

export type StatsDay = {
  date: string;
  total: number;
} & Record<Severity | "unknown", number>;

export type DeliveryHealth = {
  succeeded: number;
  failed: number;
  pending: number;
  problems: {
    destinationId: string;
    projectId: string;
    projectName: string | null;
    kind: "linear" | "github" | "webhook" | "slack";
    status: "failing" | "paused" | "error";
    lastError: string | null;
    since: string | null;
  }[];
};

export type OrgStats = {
  days: number;
  from: string;
  to: string;
  totals: {
    reports: number;
    highSeverity: number;
    users: number;
    untriaged: number;
  };
  daily: StatsDay[];
  topPages: { page: string; reports: number }[];
  topRequests: { request: string; reports: number }[];
  /** Null for an API token that cannot read integrations. */
  delivery: DeliveryHealth | null;
};

/** The environment fields a session is stored with, in the order the breakdowns show them. */
export const FACETS = [
  "browser",
  "os",
  "device",
  "release",
  "environment",
  "page",
  "user",
  "account",
] as const;
export type Facet = (typeof FACETS)[number];

export const FACET_LABEL: Record<Facet, string> = {
  browser: "Browser",
  os: "Operating system",
  device: "Device",
  release: "Release",
  environment: "Environment",
  page: "Page",
  user: "User",
  account: "Account",
};

export type SessionFacets = {
  days: number;
  total: number;
  facets: Record<Facet | "host", { value: string; count: number }[]>;
};

/** What a session's `env` may hold (the SDK's widget values and what the server read from the request). */
export type SessionEnv = Partial<
  Record<Facet | "host" | "language" | "viewport", string>
>;

export type CommentPerson = {
  userId: string;
  name: string | null;
  email: string | null;
};

export type Comment = {
  id: string;
  sessionId: string;
  projectId: string;
  author: CommentPerson & { pictureUrl: string | null };
  body: string;
  /** Milliseconds from the start of the recording, or null for the whole session. */
  atMs: number | null;
  mentions: CommentPerson[];
  createdAt: string;
  editedAt: string | null;
};

export const NOTIFICATION_SWITCHES = [
  "newReport",
  "highSeverity",
  "failingDeliveries",
  "mentions",
] as const;
export type NotificationSwitch = (typeof NOTIFICATION_SWITCHES)[number];

export type NotificationPreferences = {
  preferences: Record<NotificationSwitch, boolean>;
  defaults: Record<NotificationSwitch, boolean>;
  email: string;
};

/** The days the Insights page offers. */
export const INSIGHT_RANGES = ["7", "14", "30", "90"] as const;
export type InsightRange = (typeof INSIGHT_RANGES)[number];

export const parseRange = (value: string | null | undefined): InsightRange =>
  INSIGHT_RANGES.find((r) => r === value) ?? "14";

/** `?t=42000` on a session link: a moment of the recording, in milliseconds. */
export function parseMoment(value: string | null | undefined): number | null {
  if (!value || !/^\d{1,7}$/.test(value)) return null;
  return Number(value);
}

/** The sessions the Untriaged figure counts (insights/reads.py): finished, and nobody has triaged them yet. */
export const untriagedHref = (orgId: string, project?: string) =>
  filterHref(orgId, {
    status: "ended",
    triage: "new",
    ...(project && { project }),
  });
