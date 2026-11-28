export type EndUser = { userId?: string; accountId?: string; plan?: string };

export type TranscriptSegment = {
  role: "user" | "agent";
  text: string;
  at: number;
};

export type ConsoleEntry = { level: string; message: string; at: number };

export type NetworkEntry = {
  type: "fetch" | "xhr";
  method: string;
  url: string;
  status: number;
  durationMs: number;
  at: number;
};

export type DiagnosticEvent =
  | { kind: "console"; entry: ConsoleEntry }
  | { kind: "network"; entry: NetworkEntry };

/** Passive page context kept in a rolling window from the moment the loader runs. */
export type PageContext = {
  consoleLogs: ConsoleEntry[];
  networkRequests: NetworkEntry[];
  /** Error-only subsets retained for ticket generation and older dashboard clients. */
  consoleErrors: ConsoleEntry[];
  failedRequests: NetworkEntry[];
  clicks: { selector: string; text: string; url?: string; at: number }[];
  /** SPA route changes (masked URLs: origin + path, no query/hash). `url` is the destination. */
  navigations: { url: string; from: string; title: string; at: number }[];
};

/** Shape returned by POST /api/v1/sessions (mirrors apps/web ClientSession). */
export type ClientSessionInfo = {
  provider: "openai" | "mock";
  model: string;
  clientSecret: string;
  expiresAt: number;
  connectUrl: string;
  instructions: string;
};

/** Full POST /api/v1/sessions response. `sessionToken` ("sst_...") authorises every later call; memory only. */
export type CreatedSession = {
  sessionId: string;
  sessionToken: string;
  maxSessionSeconds: number;
  realtime: ClientSessionInfo;
};

/** Why a session ended; sent as `endReason` on /end (the pagehide beacon uses "page-unload"). */
export const END_REASONS = [
  "user",
  "agent",
  "timeout",
  "share-stopped",
  "page-unload",
  "error",
] as const;
export type EndReason = (typeof END_REASONS)[number];

export const isEndReason = (value: unknown): value is EndReason =>
  (END_REASONS as readonly unknown[]).includes(value);

/** Body of POST /sessions/{id}/end. */
export type EndPayload = {
  transcript: TranscriptSegment[];
  context: PageContext;
  usage: Record<string, unknown>;
  endReason: EndReason;
};

/** Progress while a session is running. Terminal results arrive through `onFinish` instead. */
export type SessionStatus =
  "connecting" | "listening" | "wrapping-up" | "uploading";

/** What the panel shows while a report is in progress: `preparing` covers the permission prompts, before a session exists. */
export type LiveStatus = "preparing" | SessionStatus;

/** How a session ended, reported exactly once per attempt (a failed send can be retried and reports again). */
export type SessionOutcome =
  /** The server accepted /end. For endReason "error" the failure is reported as `error` instead. */
  | {
      kind: "sent";
      sessionId: string;
      endReason: EndReason;
      uploadFailures: number;
    }
  /** /end failed after its retries; the payload is kept so `retry()` can send it again. */
  | { kind: "send-failed"; sessionId: string; message: string }
  /** Could not start, or the agent failed. Capture is already stopped; `message` is ready to show. */
  | { kind: "error"; message: string }
  | { kind: "cancelled" };

export type SessionOptions = {
  apiBase: string;
  publicKey: string;
  user: EndUser | null;
  screen: MediaStream;
  mic: MediaStream;
  getContext: () => PageContext;
  /** SPA navigation feed from the loader (so session.js needn't bundle its own history patch). */
  subscribeNavigation?: (
    listener: (n: {
      from: string;
      to: string;
      title: string;
      at: number;
    }) => void,
  ) => () => void;
  /** Full diagnostic feed during an active session; the page context above remains a rolling pre-session buffer. */
  subscribeDiagnostics?: (
    listener: (event: DiagnosticEvent) => void,
  ) => () => void;
  onStatus: (status: SessionStatus) => void;
  onTranscript: (segment: TranscriptSegment) => void;
  /** Fires once, `secondsLeft` before the session cap. */
  onWarning?: (secondsLeft: number) => void;
  onFinish: (outcome: SessionOutcome) => void;
};

/** Returned synchronously, so Done and Cancel work from the moment the session starts (before the server answers). */
export type SessionHandle = {
  /** Ends the session (idempotent, the first reason wins). Resolves once uploads have drained and the server was told. */
  end: (reason: EndReason) => Promise<void>;
  /** Stops everything and discards the session server-side. Ignored once an end has started. */
  cancel: () => Promise<void>;
  /** After a `send-failed` outcome: sends the kept /end payload again. */
  retry: () => Promise<void>;
};

/**
 * What session.js hands to the loader. session.js is a classic script too (a cross-origin `import()` would need
 * CORS headers on the SDK files), so it registers itself under this `Symbol.for` key instead of exporting.
 */
export type SessionModule = {
  startSession: (options: SessionOptions) => SessionHandle;
};
export const SESSION_MODULE_KEY = "showbug.session";
