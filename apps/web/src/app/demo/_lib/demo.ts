/**
 * The public demo's logic, kept out of the components so it can be tested: what the visitor agrees to, whether
 * their browser can record, and how the page waits for their report (docs/public-demo.md).
 */

/** What the visitor accepts before the Report button appears. */
export const CONSENT_POINTS = [
  "You'll share this browser tab only, and your microphone.",
  "Your report (the AI summary and the transcript of what you say) becomes a public GitHub issue.",
  "Don't say anything personal: no names, emails or account details.",
  "The recording is never published, and it's deleted within a day.",
] as const;

/** Whether this browser can make a report: desktop Chrome (Chromium) with tab capture. */
export function canRecord(nav: {
  userAgent: string;
  mediaDevices?: { getDisplayMedia?: unknown };
}): boolean {
  const ua = nav.userAgent;
  const chromium = /\bChrome\/\d/.test(ua) && !/\b(Mobile|Android)\b/.test(ua);
  return chromium && typeof nav.mediaDevices?.getDisplayMedia === "function";
}

/** The Report button appears once the visitor agreed and, when Turnstile is on, passed its check. */
export function readyToRecord(opts: {
  accepted: boolean;
  challengeRequired: boolean;
  challengeToken: string | null;
}): boolean {
  return opts.accepted && (!opts.challengeRequired || !!opts.challengeToken);
}

export type IssueStatus =
  | "none"
  | "pending"
  | "creating"
  | "created"
  | "skipped"
  | "failed"
  | "review"
  | "rejected";

/** The redacted report the API shows the visitor who made it (apps/api/app/tenancy/demo.py `public_view`). */
export type DemoReport = {
  status: "recording" | "ended";
  title: string | null;
  summary: string | null;
  expected: string;
  actual: string;
  reproSteps: string[];
  transcript: { role: "user" | "agent"; text: string }[];
  consoleErrors: { level: string; message: string }[];
  failedRequests: { method: string; url: string; status: number }[];
  browser: string | null;
  issue: { status: IssueStatus; url: string | null; reason: string | null };
};

/** Nothing more will change: the summary is written and the issue was filed, or was not and won't be. */
export function settled(report: DemoReport): boolean {
  const issue = report.issue.status;
  const final = ["created", "skipped", "failed", "rejected", "none"].includes(
    issue,
  );
  return report.status === "ended" && !!report.summary && final;
}

/** What the payoff page says about the public issue. */
export function issueMessage(report: DemoReport | null, slow: boolean): string {
  const issue = report?.issue;
  if (issue?.status === "created" && issue.url)
    return "Your report is now a public GitHub issue.";
  if (issue?.status === "skipped" && issue.reason === "moderation")
    return "Our automatic check flagged this report, so it wasn't filed publicly. You can still read it here.";
  if (issue?.status === "skipped" || issue?.status === "none")
    return "No issue was filed for this report.";
  if (issue?.status === "failed" || issue?.status === "rejected")
    return "The issue couldn't be filed. You can still read your report here.";
  return slow
    ? "Filing the issue is taking longer than usual. It will appear in the demo repository in a few minutes."
    : "Filing the public GitHub issue…";
}

export type PollOutcome = "settled" | "slow" | "gone";

/**
 * Asks for the report every `intervalMs` until it is settled, gone (404: deleted, or not this visitor's), or
 * `timeoutMs` has passed ("slow": the page says delivery is slow and stops asking). A failed request is tried again.
 */
export async function pollReport(
  fetchReport: () => Promise<DemoReport | null>,
  onReport: (report: DemoReport) => void,
  opts: {
    intervalMs?: number;
    timeoutMs?: number;
    sleep?: (ms: number) => Promise<void>;
    now?: () => number;
    signal?: AbortSignal;
  } = {},
): Promise<PollOutcome> {
  const interval = opts.intervalMs ?? 2000;
  const timeout = opts.timeoutMs ?? 90_000;
  const sleep =
    opts.sleep ?? ((ms: number) => new Promise((r) => setTimeout(r, ms)));
  const now = opts.now ?? Date.now;
  const until = now() + timeout;
  for (;;) {
    if (opts.signal?.aborted) return "slow";
    let report: DemoReport | null | undefined;
    try {
      report = await fetchReport();
    } catch {
      report = undefined; // the network: try again
    }
    if (report === null) return "gone";
    if (report) {
      onReport(report);
      if (settled(report)) return "settled";
    }
    if (now() + interval > until) return "slow";
    await sleep(interval);
  }
}

/** The browser's request for the visitor's report. null: there is no such report for this token. */
export function reportFetcher(opts: {
  apiUrl: string;
  publicKey: string;
  sessionId: string;
  viewToken: string;
}): () => Promise<DemoReport | null> {
  return async () => {
    const res = await fetch(
      `${opts.apiUrl}/api/v1/demo/sessions/${encodeURIComponent(opts.sessionId)}`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Public-Key": opts.publicKey,
        },
        body: JSON.stringify({ token: opts.viewToken }),
      },
    );
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(`report: HTTP ${res.status}`);
    return (await res.json()) as DemoReport;
  };
}
