/**
 * A failed call to the Showbug API. `status` 0 means no HTTP response at all (offline, blocked by CORS, timed out);
 * `code` is the server's `{"error": "<code>"}` or one of "network", "timeout", "aborted", "bad_response".
 */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(status: number, code: string) {
    super(`${code} (${status})`);
    this.name = "ShowbugApiError";
    this.status = status;
    this.code = code;
  }
}

/** The voice agent could not connect (`connect`) or dropped mid-session (`lost`). */
export class AgentError extends Error {
  readonly stage: "connect" | "lost";
  constructor(stage: "connect" | "lost", cause?: unknown) {
    super(cause instanceof Error ? cause.message : `agent ${stage}`);
    this.name = "ShowbugAgentError";
    this.stage = stage;
  }
}

/**
 * The tab or the microphone could not be shared. `surface` means the reporter picked a window or a whole screen
 * instead of a browser tab; `cause` is the browser's own error for `screen` and `mic`.
 */
export class StartError extends Error {
  readonly stage: "screen" | "mic" | "surface";
  readonly cause: unknown;
  constructor(stage: "screen" | "mic" | "surface", cause?: unknown) {
    super(`could not start (${stage})`);
    this.name = "ShowbugStartError";
    this.stage = stage;
    this.cause = cause;
  }
}

// loader.js and session.js are separate bundles, each with its own copy of these classes, so match by name.
const isNamed = (e: unknown, name: string): boolean =>
  e instanceof Error && e.name === name;
export const isApiError = (e: unknown): e is ApiError =>
  isNamed(e, "ShowbugApiError");
export const isAgentError = (e: unknown): e is AgentError =>
  isNamed(e, "ShowbugAgentError");
export const isStartError = (e: unknown): e is StartError =>
  isNamed(e, "ShowbugStartError");

/** Failures worth another try: no response at all, any 5xx, and 429. Every other 4xx is final. */
export const isRetryable = (e: unknown): boolean =>
  isApiError(e) && (e.status === 0 || e.status >= 500 || e.status === 429);
