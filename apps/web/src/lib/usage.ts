/**
 * An organisation's plan and usage as the Usage page shows it (apps/api, `GET /api/v1/orgs/{org}/usage`,
 * docs/usage.md). Informational only: nothing is refused when a meter passes its plan's figure.
 */

export type UsageLevel = "ok" | "warning" | "reached";

export type UsagePlan = {
  id: string;
  name: string;
  /** Reports included a period; null: no limit in the plan. */
  reportsPerPeriod: number | null;
  maxReportSeconds: number | null;
  projects: number | null;
  /** null: unlimited. */
  seats: number | null;
  retentionDaysChoices: number[];
  orgDailySessions: number | null;
  features: string[];
  /** Entitlements Showbug changed for this organisation. */
  overridden: string[];
};

export type ProjectUsage = {
  projectId: string;
  /** null: a project that no longer exists. */
  name: string | null;
  reports: number;
  sessions: number;
  voiceSeconds: number;
  storageBytes: number;
  deliveries: number;
};

export type UsageTrendPoint = {
  period: string;
  reports: number;
  sessions: number;
  voiceSeconds: number;
};

export type Usage = {
  /** A calendar month in UTC, YYYY-MM. */
  period: string;
  current: boolean;
  periodStart: string;
  /** The first instant after the period. */
  periodEnd: string;
  plan: UsagePlan;
  meters: {
    reports: { used: number; included: number | null };
    sessions: number;
    voiceCalls: number;
    voiceSeconds: number;
    storageBytes: number;
    deliveries: number;
    aiSummaries: number;
    projects: { used: number; allowed: number | null };
    seats: { used: number; allowed: number | null };
    retention: { days: number; max: number | null };
  };
  percent: number | null;
  level: UsageLevel;
  byProject: ProjectUsage[];
  /** The last six periods, oldest first. */
  trend: UsageTrendPoint[];
};

export const WARNING_AT = 80;
export const REACHED_AT = 100;

const PERIOD = /^\d{4}-(0[1-9]|1[0-2])$/;
export const isPeriod = (value: string | null | undefined): value is string =>
  !!value && PERIOD.test(value);

/** The share of `allowed` used, as a whole percent; null when there is no limit to measure against. */
export function percentOf(used: number, allowed: number | null): number | null {
  if (allowed === null || allowed <= 0) return null;
  return Math.floor((used * 100) / allowed);
}

/** The bar's state: amber from 80%, red from 100%, as the API's `level`. */
export function levelOf(percent: number | null): UsageLevel {
  if (percent === null) return "ok";
  return percent >= REACHED_AT
    ? "reached"
    : percent >= WARNING_AT
      ? "warning"
      : "ok";
}

/** What a meter's bar is filled to (capped at 100) and how it reads aloud. */
export function meter(
  label: string,
  used: number,
  allowed: number | null,
  unit = "",
) {
  const percent = percentOf(used, allowed);
  const level = levelOf(percent);
  const amount =
    allowed === null
      ? `${formatCount(used)}${unit} used, no limit`
      : `${formatCount(used)}${unit} of ${formatCount(allowed)}${unit} used`;
  return {
    percent,
    level,
    fill: percent === null ? 0 : Math.min(100, percent),
    label: `${label}: ${amount}${percent === null ? "" : ` (${percent}%)`}${
      level === "reached"
        ? ", plan figure reached"
        : level === "warning"
          ? ", nearing the plan figure"
          : ""
    }`,
  };
}

/**
 * The dashboard banner for owners and admins: nothing below 80% of the reports included; a note from 80%;
 * another at 100%. Only for the current period, and nothing stops working.
 */
export function bannerText(
  usage: Pick<Usage, "current" | "meters">,
): string | null {
  if (!usage.current) return null;
  const { used, included } = usage.meters.reports;
  const percent = percentOf(used, included);
  if (percent === null || percent < WARNING_AT) return null;
  if (percent >= REACHED_AT)
    return `You've used all ${formatCount(included!)} reports in your plan this month (${percent}%). Reports keep working; contact us to change your plan.`;
  return `You've used ${percent}% of the reports in your plan this month.`;
}

const NUMBER = new Intl.NumberFormat("en-US");
export const formatCount = (n: number) => NUMBER.format(n);

/** Seconds as whole minutes, the way the plan counts voice. */
export const formatMinutes = (seconds: number) =>
  `${NUMBER.format(Math.round(seconds / 60))} min`;

const UNITS = ["B", "KB", "MB", "GB", "TB"] as const;
export function formatBytes(bytes: number): string {
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = unit === 0 || value >= 10 ? 0 : 1;
  return `${value.toFixed(digits)} ${UNITS[unit]}`;
}

/** "2026-12" as "December 2026" (or "Dec" short), in UTC. */
export function periodLabel(period: string, style: "long" | "short" = "long") {
  const [year, month] = period.split("-").map(Number);
  return new Date(Date.UTC(year!, month! - 1, 1)).toLocaleDateString("en-US", {
    timeZone: "UTC",
    month: style,
    ...(style === "long" && { year: "numeric" }),
  });
}

/** The period's dates as "1 Dec – 31 Dec 2026" (the end is exclusive in the API). */
export function periodRange(start: string, end: string) {
  const fmt = (iso: string, year: boolean) =>
    new Date(iso).toLocaleDateString("en-GB", {
      timeZone: "UTC",
      day: "numeric",
      month: "short",
      ...(year && { year: "numeric" }),
    });
  const last = new Date(Date.parse(end) - 1).toISOString();
  return `${fmt(start, false)} – ${fmt(last, true)}`;
}

/** The previous `n` periods ending with `period`, newest first: the period picker's choices. */
export function recentPeriods(period: string, n: number): string[] {
  const [year, month] = period.split("-").map(Number);
  return Array.from({ length: n }, (_, i) => {
    const d = new Date(Date.UTC(year!, month! - 1 - i, 1));
    return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
  });
}

const csvCell = (value: string | number) => {
  const text = String(value);
  // Quote what needs it, and keep a spreadsheet from reading a cell as a formula.
  const safe = /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
};

/** The period's usage per project, and the total, as CSV for a spreadsheet. */
export function usageCsv(usage: Usage): string {
  const head = [
    "period",
    "project_id",
    "project",
    "reports",
    "sessions",
    "voice_minutes",
    "storage_mb",
    "deliveries",
  ];
  const row = (
    id: string,
    name: string,
    p: Omit<ProjectUsage, "projectId" | "name">,
  ) => [
    usage.period,
    id,
    name,
    p.reports,
    p.sessions,
    Math.round((p.voiceSeconds / 60) * 10) / 10,
    Math.round((p.storageBytes / 1024 ** 2) * 10) / 10,
    p.deliveries,
  ];
  const m = usage.meters;
  const lines = [
    head,
    ...usage.byProject.map((p) =>
      row(p.projectId, p.name ?? "Deleted project", p),
    ),
    row("", "Total", {
      reports: m.reports.used,
      sessions: m.sessions,
      voiceSeconds: m.voiceSeconds,
      storageBytes: m.storageBytes,
      deliveries: m.deliveries,
    }),
  ];
  return `${lines.map((line) => line.map(csvCell).join(",")).join("\n")}\n`;
}

/** How a plan figure reads: a number, or "Unlimited". */
export const limitText = (value: number | null, unit = "") =>
  value === null ? "Unlimited" : `${formatCount(value)}${unit}`;

export const FEATURE_LABEL: Record<string, string> = {
  integrations: "Linear, GitHub, Slack and webhooks",
  replay: "Session replay",
  console: "Console capture",
  network: "Network capture",
  masking: "Privacy masking",
  insights: "Insights",
  triage: "Triage",
  audit_log: "Audit log",
  api_tokens: "API tokens",
  cli: "CLI",
  mcp: "MCP server",
};
