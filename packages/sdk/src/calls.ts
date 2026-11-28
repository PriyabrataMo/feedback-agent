import type { ApiClient } from "./api";
import { ApiError, isApiError, isRetryable } from "./errors";
import {
  CANCEL_RETRY_DELAYS_MS,
  END_RETRY_DELAYS_MS,
  UPLOAD_RETRY_DELAYS_MS,
  withRetry,
  type Sleep,
} from "./retry";
import type { CreatedSession, EndPayload, EndUser } from "./types";

const CREATE_TIMEOUT_MS = 30_000;
const UPLOAD_TIMEOUT_MS = 30_000;

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null;

function isCreatedSession(v: unknown): v is CreatedSession {
  if (!isRecord(v) || !isRecord(v.realtime)) return false;
  return (
    typeof v.sessionId === "string" &&
    v.sessionId !== "" &&
    typeof v.sessionToken === "string" &&
    v.sessionToken !== "" &&
    typeof v.maxSessionSeconds === "number" &&
    Number.isFinite(v.maxSessionSeconds) &&
    v.maxSessionSeconds > 0
  );
}

/** POST /sessions. Not retried: a second attempt could open a second session. */
export async function createSession(
  api: ApiClient,
  body: { url: string; user: EndUser | null },
  signal?: AbortSignal,
): Promise<CreatedSession> {
  const res = await api.post<unknown>("/sessions", body, {
    signal,
    timeoutMs: CREATE_TIMEOUT_MS,
  });
  if (!isCreatedSession(res)) throw new ApiError(201, "bad_response");
  return res;
}

/** The session-scoped endpoints, each sent with the session token. */
export type SessionApi = {
  uploadUrl: (seq: number, contentType: string) => Promise<{ url: string }>;
  events: (seq: number, events: unknown[]) => Promise<void>;
  /** Idempotent on the server, so temporary failures are simply sent again. Rejects once the retries run out. */
  end: (payload: EndPayload) => Promise<void>;
  /** Idempotent too. Rejects once the (few) retries run out. */
  cancel: () => Promise<void>;
};

export function sessionApi(
  api: ApiClient,
  {
    sessionId,
    sessionToken,
  }: Pick<CreatedSession, "sessionId" | "sessionToken">,
  sleep?: Sleep,
): SessionApi {
  const path = (suffix: string) => `/sessions/${sessionId}${suffix}`;
  return {
    uploadUrl: async (seq, contentType) => {
      const res = await api.post<{ url?: unknown }>(
        path("/upload-url"),
        { seq, contentType },
        { sessionToken },
      );
      if (typeof res?.url !== "string") throw new ApiError(200, "bad_response");
      return { url: res.url };
    },
    events: async (seq, events) => {
      await api.post(path("/events"), { seq, events }, { sessionToken });
    },
    end: async (payload) => {
      await withRetry(
        () => api.post(path("/end"), payload, { sessionToken }),
        { delaysMs: END_RETRY_DELAYS_MS, sleep },
      );
    },
    cancel: async () => {
      // keepalive: the panel closes without waiting, and the request should outlive a page unload.
      await withRetry(
        () => api.post(path("/cancel"), {}, { sessionToken, keepalive: true }),
        { delaysMs: CANCEL_RETRY_DELAYS_MS, sleep },
      );
    },
  };
}

/** Retried like any call, except when the session is over budget (retrying cannot help). A refused PUT is retried too. */
export const shouldRetryUpload = (e: unknown): boolean =>
  !isApiError(e) ||
  e.code === "upload_failed" ||
  (isRetryable(e) && e.code !== "session_budget_exceeded");

/** PUTs one recorded chunk to its presigned URL, asking for a fresh URL on every attempt. */
export async function uploadChunk(
  session: SessionApi,
  apiBase: string,
  seq: number,
  blob: Blob,
  contentType: string,
  { fetch: fetchImpl, sleep }: { fetch?: typeof fetch; sleep?: Sleep } = {},
): Promise<void> {
  const doFetch: typeof fetch =
    fetchImpl ?? ((input, init) => fetch(input, init));
  await withRetry(
    async () => {
      const { url } = await session.uploadUrl(seq, contentType);
      const target = url.startsWith("/")
        ? apiBase.replace(/\/$/, "") + url
        : url;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), UPLOAD_TIMEOUT_MS);
      let res: Response;
      try {
        res = await doFetch(target, {
          method: "PUT",
          body: blob,
          headers: { "Content-Type": contentType },
          signal: controller.signal,
        });
      } catch {
        throw new ApiError(0, "network");
      } finally {
        clearTimeout(timer);
      }
      if (!res.ok) throw new ApiError(res.status, "upload_failed");
    },
    { delaysMs: UPLOAD_RETRY_DELAYS_MS, shouldRetry: shouldRetryUpload, sleep },
  );
}

/**
 * What a refused session-scoped call says about the session: "closed" (the server ended it, for example at its
 * time cap) or "gone" (unknown, expired, or the token is not accepted). Anything else is just a failed call.
 */
export type SessionProblem = "closed" | "gone";

export function sessionProblem(error: unknown): SessionProblem | null {
  if (!isApiError(error)) return null;
  if (error.status === 409) return "closed";
  if (error.status === 401 || error.status === 404 || error.status === 410)
    return "gone";
  return null;
}
