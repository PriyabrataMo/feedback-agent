/** How long a "disconnected" peer connection may take to come back before the agent counts as lost. */
export const DISCONNECT_GRACE_MS = 8000;

export type ConnectionVerdict = "ok" | "wait" | "lost";

/** Reads RTCPeerConnection.connectionState: `disconnected` often heals by itself, `failed` and `closed` never do. */
export function connectionVerdict(state: string): ConnectionVerdict {
  if (state === "failed" || state === "closed") return "lost";
  if (state === "disconnected") return "wait";
  return "ok";
}

/**
 * Provider `error` events are mostly a single rejected event (a bad request, a response already running) and the
 * conversation carries on. Only these end it.
 */
export function isFatalRealtimeError(error: unknown): boolean {
  if (typeof error !== "object" || error === null) return false;
  const { type, code } = error as { type?: unknown; code?: unknown };
  return type === "server_error" || code === "session_expired";
}
