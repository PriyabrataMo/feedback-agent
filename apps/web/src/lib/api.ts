/** Where the FastAPI backend (apps/api) lives, and the shape of a recorded session. */
export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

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
  summary?: string | null;
  ticketUrl?: string | null;
  ticketStatus?: string | null;
  reproSteps?: unknown[] | null;
};

export type SessionDetail = Session & {
  mediaChunks: number;
  replaySegments: number;
};
