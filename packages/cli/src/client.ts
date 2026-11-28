import { isRow } from "./output";

/** exit: 1 API error, 2 usage, 3 auth, 4 network. `body` is the API's own error object, passed through. */
export class CliError extends Error {
  constructor(
    public code: string,
    message: string,
    public exit: number,
    public status: number | null = null,
    public body: object = {},
  ) {
    super(message);
  }
}

export const usage = (message: string) => new CliError("usage", message, 2);

export type Query = Record<string, string | undefined>;
export type Req = {
  query?: Query;
  body?: unknown;
  /** Idempotency-Key: makes a retried create safe, so it is retried. */
  key?: string;
  /** Retry although the request has no key (a poll: asking twice changes nothing). */
  retry?: boolean;
  /** Hand back a 3xx as it is instead of following it (the caller decides what to send onward). */
  manual?: boolean;
  /** For a body that streams (a recording): the whole request may take this long. Default 30 s. */
  timeoutMs?: number;
};
export type Client = (
  method: string,
  path: string,
  req?: Req,
) => Promise<unknown>;
export type Fetcher = (
  method: string,
  path: string,
  req?: Req,
) => Promise<Response>;

type Options = {
  apiUrl: string;
  /** None for the endpoints that sign in (no Authorization header is sent). */
  token?: string;
  ua: string;
  sleep: (ms: number) => Promise<void>;
  onRetry?: (note: string) => void;
};

const RETRY = new Set([429, 502, 503, 504]);

const reason = (e: unknown) => {
  const c = (e as { cause?: unknown })?.cause ?? e;
  return String((c as { code?: unknown })?.code ?? (c as Error)?.message ?? c);
};

/** Retry-After (seconds or a date), else 0.5 s, 1 s, 2 s; never more than 30 s. */
const wait = (header: string | null, attempt: number) => {
  const secs = header?.trim() ? Number(header) : NaN;
  const ms = Number.isFinite(secs)
    ? secs * 1000
    : Date.parse(header ?? "") - Date.now();
  return Math.min(
    Number.isFinite(ms) ? Math.max(ms, 0) : 500 * 2 ** attempt,
    30_000,
  );
};

/** The answer's JSON, or the CliError its status and `{error:{code,message,...}}` body make. */
export async function read(res: Response): Promise<unknown> {
  const text = res.status === 204 ? "" : await res.text();
  let data: unknown;
  try {
    data = text ? JSON.parse(text) : undefined;
  } catch {
    data = undefined;
  }
  if (res.ok) {
    if (text && data === undefined)
      throw new CliError(
        "bad_response",
        `the API answered ${res.status} with something that is not JSON; check the API URL`,
        1,
        res.status,
      );
    return data ?? { ok: true };
  }
  const e = isRow(data) ? data.error : undefined; // {code,message}, or the data plane's bare string
  const obj = isRow(e) ? e : {};
  const bare = typeof e === "string" ? e : undefined;
  throw new CliError(
    String(obj.code ?? bare ?? `http_${res.status}`),
    String(obj.message ?? bare ?? (res.statusText || `HTTP ${res.status}`)),
    res.status === 401 || res.status === 403 ? 3 : 1,
    res.status,
    obj,
  );
}

/** One request to the API with the retries below; hands back the final response unread. */
export function createFetcher(o: Options): Fetcher {
  return async (
    method,
    path,
    { query = {}, body, key, retry, manual, timeoutMs = 30_000 } = {},
  ) => {
    const url = new URL(
      o.apiUrl + (path.startsWith("/api/") ? path : `/api/v1${path}`),
    );
    for (const [k, v] of Object.entries(query))
      if (v !== undefined) url.searchParams.set(k, v);
    const headers: Record<string, string> = {
      accept: "application/json",
      "user-agent": o.ua,
    };
    if (o.token) headers.authorization = `Bearer ${o.token}`;
    if (body !== undefined) headers["content-type"] = "application/json";
    if (key) headers["idempotency-key"] = key;
    // A repeated POST/PATCH could duplicate its effect; only the key (or a poll) makes it safe.
    const safe = method === "GET" || method === "DELETE" || !!key || !!retry;
    for (let attempt = 0; ; attempt++) {
      let res: Response | undefined;
      let why = "";
      try {
        res = await fetch(url, {
          method,
          headers,
          body: body === undefined ? undefined : JSON.stringify(body),
          redirect: manual ? "manual" : "follow",
          signal: AbortSignal.timeout(timeoutMs),
        });
      } catch (e) {
        why = reason(e);
      }
      if (safe && attempt < 3 && (!res || RETRY.has(res.status))) {
        const ms = wait(res?.headers.get("retry-after") ?? null, attempt);
        o.onRetry?.(
          `retrying in ${Math.ceil(ms / 1000)}s (${res ? `HTTP ${res.status}` : why})`,
        );
        await res?.body?.cancel();
        await o.sleep(ms);
        continue;
      }
      if (!res)
        throw new CliError(
          "network_error",
          `cannot reach ${o.apiUrl}: ${why}`,
          4,
        );
      return res;
    }
  };
}

export function createClient(o: Options): Client {
  const send = createFetcher(o);
  return async (method, path, req) => read(await send(method, path, req));
}
