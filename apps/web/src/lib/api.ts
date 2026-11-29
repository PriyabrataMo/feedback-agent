import type { Priority, Triage } from "./triage";
import type { SessionEnv } from "@/lib/insights";

/** The shape of a recorded session, as the FastAPI backend (apps/api) returns it. */
export type TranscriptSegment = {
  role: "user" | "agent";
  text: string;
  at: number;
};

export type Session = {
  id: string;
  projectId: string;
  status: "active" | "ended" | "abandoned";
  url: string;
  userAgent: string;
  endUser: { userId?: string; accountId?: string; plan?: string } | null;
  /** Browser, OS, device, release, environment, page…: what the widget sent and the server read. Older sessions have none. */
  env?: SessionEnv | null;
  realtimeProvider: string;
  startedAt: string;
  endedAt: string | null;
  prefix: string;
  transcript: TranscriptSegment[];
  context: {
    /** Added by full diagnostic capture; older sessions don't have these. */
    consoleLogs?: unknown[];
    networkRequests?: unknown[];
    consoleErrors: unknown[];
    failedRequests: unknown[];
    clicks: unknown[];
    /** Added by the multi-page work; older sessions don't have it. */
    navigations?: unknown[];
  } | null;
  usage: Record<string, unknown> | null;
  /** Ticket fields written by the worker; absent until it has run. */
  title?: string | null;
  summary?: string | null;
  /** What the summary wrote (the API reads them out of the stored draft); null until it exists. */
  severity?: "low" | "medium" | "high" | "critical" | null;
  area?: string | null;
  frequency?: "always" | "sometimes" | "once" | "unknown" | null;
  confidence?: "low" | "medium" | "high" | null;
  expected?: string | null;
  actual?: string | null;
  missingInfo?: string[] | null;
  /** ready: drafted. pending: ended and waiting for it. null: still recording, or abandoned. */
  summaryStatus?: "ready" | "pending" | null;
  ticketUrl?: string | null;
  ticketStatus?: string | null;
  ticketError?: string | null;
  /** Why an ended session got no ticket: "empty" (nothing was reported). */
  ticketSkipReason?: string | null;
  reproSteps?: unknown[] | null;
  /** Triage: where the report stands, who has it, how urgent it is (app/tenancy/triage.py). Absent reads as `new`. */
  triage?: Triage;
  /** A member's user id, or null. */
  assigneeId?: string | null;
  priority?: Priority | null;
};

export type SessionDetail = Session & {
  mediaChunks: number;
  replaySegments: number;
  /** The issues this session made, one for each tracker that created one. */
  tickets: {
    kind: "linear" | "github";
    externalId: string | null;
    url: string | null;
  }[];
  /** Trackers it is still on its way to: `ticketStatus` is `created` from the first issue on. */
  ticketsPending?: number;
};
