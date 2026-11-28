import { ApiError } from "./errors";

/** Each request gives up after this long (reported as an ApiError with status 0 and code "timeout"). */
export const DEFAULT_TIMEOUT_MS = 20_000;

export type CallOptions = {
  /** Sent as X-Session-Token; required by every session-scoped endpoint. */
  sessionToken?: string;
  timeoutMs?: number;
  /** Aborting rejects with an ApiError whose code is "aborted". */
  signal?: AbortSignal;
  /** Lets the request finish after the page is gone (browsers cap such bodies at 64 KiB). */
  keepalive?: boolean;
};

export type ApiClient = {
  /** Absolute URL for an API path, e.g. "/sessions" becomes `${apiBase}/api/v1/sessions`. */
  url: (path: string) => string;
  get: <T>(path: string, options?: CallOptions) => Promise<T>;
  post: <T>(path: string, body: unknown, options?: CallOptions) => Promise<T>;
};

type ClientConfig = {
  apiBase: string;
  publicKey: string;
  /** Tests inject a fake; by default the global fetch is looked up per call (the page may wrap it later). */
  fetch?: typeof fetch;
};

/** Server errors look like `{"error": "<code>"}`; anything else falls back to `http_<status>`. */
async function errorCode(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { error?: unknown };
    if (typeof body?.error === "string" && body.error) return body.error;
  } catch {
    /* not JSON */
  }
  return `http_${res.status}`;
}

export function createApiClient({
  apiBase,
  publicKey,
  fetch: fetchImpl,
}: ClientConfig): ApiClient {
  const base = `${apiBase.replace(/\/$/, "")}/api/v1`;
  const url = (path: string) => base + path;
  const doFetch: typeof fetch =
    fetchImpl ?? ((input, init) => fetch(input, init));

  async function request<T>(
    method: "GET" | "POST",
    path: string,
    body: unknown,
    { sessionToken, timeoutMs = DEFAULT_TIMEOUT_MS, signal, keepalive }: CallOptions,
  ): Promise<T> {
    const headers: Record<string, string> = { "X-Public-Key": publicKey };
    if (sessionToken) headers["X-Session-Token"] = sessionToken;
    if (body !== undefined) headers["Content-Type"] = "application/json";

    const controller = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
    const forwardAbort = () => controller.abort();
    if (signal?.aborted) controller.abort();
    else signal?.addEventListener("abort", forwardAbort, { once: true });

    try {
      let res: Response;
      try {
        res = await doFetch(url(path), {
          method,
          headers,
          body: body === undefined ? undefined : JSON.stringify(body),
          signal: controller.signal,
          keepalive,
          credentials: "omit",
        });
      } catch {
        // fetch only throws when there is no response at all: offline, blocked by CORS, aborted or timed out.
        throw new ApiError(
          0,
          timedOut ? "timeout" : signal?.aborted ? "aborted" : "network",
        );
      }
      if (!res.ok) throw new ApiError(res.status, await errorCode(res));
      try {
        return (await res.json()) as T;
      } catch {
        throw timedOut
          ? new ApiError(0, "timeout")
          : new ApiError(res.status, "bad_response");
      }
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", forwardAbort);
    }
  }

  return {
    url,
    get: (path, options = {}) => request("GET", path, undefined, options),
    post: (path, body, options = {}) => request("POST", path, body, options),
  };
}
