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

/** Shape returned by POST /api/v1/sessions (RealtimeClientSession.to_api in apps/api). */
export type ClientSessionInfo = {
  provider: "openai" | "mock";
  model: string;
  clientSecret: string;
  expiresAt: number;
  connectUrl: string;
  instructions: string;
};

export type SessionStatus =
  "connecting" | "listening" | "wrapping-up" | "uploading" | "done" | "error";

export type SessionOptions = {
  apiBase: string;
  publicKey: string;
  user: EndUser | null;
  screen: MediaStream;
  mic: MediaStream;
  getContext: () => PageContext;
  /** Hide all page text, not just fields: the replay's text nodes and the video boxes of text (data-mask-all-text). */
  maskAllText?: boolean;
  /** The site's release and environment (data-release, data-environment), for the dashboard's filters. */
  release?: string;
  environment?: string;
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
  /** Tells the loader a URL is the SDK's own (uploads, the agent handshake), so it stays out of the diagnostics. */
  markOwn?: (url: string) => void;
  onStatus: (status: SessionStatus, detail?: string) => void;
  onTranscript: (segment: TranscriptSegment) => void;
  /** The API has accepted the session: how long it may run, for the loader's clock. */
  onStarted?: (info: {
    maxSeconds: number;
    sessionId: string;
    /** Only for the public demo: the visitor's key to their own report. */
    viewToken?: string;
  }) => void;
  /** The public demo's Turnstile token, read as the session starts (data-challenge on the script tag). */
  challenge?: () => string | undefined;
};

export type SessionHandle = {
  /** Ends the session (idempotent). Resolves once uploads have drained and the server has been told. */
  end: (
    reason: "user" | "agent" | "timeout" | "share-stopped",
  ) => Promise<void>;
};
