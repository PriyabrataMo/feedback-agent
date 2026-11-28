import type { EndPayload } from "./types";

/** Browsers cap a beacon body at about 64 KiB; stay a little under it. */
export const BEACON_MAX_BYTES = 60_000;

/** UTF-8 size of `text`, which is what goes over the wire. */
export const byteLength = (text: string): number =>
  new TextEncoder().encode(text).length;

export type BeaconInput = {
  publicKey: string;
  sessionToken: string;
  payload: EndPayload;
};

/**
 * Body for the pagehide beacon. sendBeacon cannot set headers, so the credentials ride in the JSON body (the server
 * only reads them from there when the headers are absent). Over the size cap, the oldest entries are dropped first,
 * in this order: console logs, network requests, clicks, navigations, console errors, failed requests, transcript.
 */
export function buildBeaconBody(
  { publicKey, sessionToken, payload }: BeaconInput,
  maxBytes = BEACON_MAX_BYTES,
): string {
  const context = {
    ...payload.context,
    consoleLogs: [...payload.context.consoleLogs],
    networkRequests: [...payload.context.networkRequests],
    clicks: [...payload.context.clicks],
    navigations: [...payload.context.navigations],
    consoleErrors: [...payload.context.consoleErrors],
    failedRequests: [...payload.context.failedRequests],
  };
  const transcript = [...payload.transcript];
  const body = {
    publicKey,
    sessionToken,
    transcript,
    context,
    usage: payload.usage,
    endReason: payload.endReason,
  };

  let json = JSON.stringify(body);
  let size = byteLength(json);
  if (size <= maxBytes) return json;

  const droppable: unknown[][] = [
    context.consoleLogs,
    context.networkRequests,
    context.clicks,
    context.navigations,
    context.consoleErrors,
    context.failedRequests,
    transcript,
  ];
  for (const list of droppable) {
    while (list.length > 0 && size > maxBytes) {
      // Each item costs its own JSON plus a comma (the last one costs no comma, so this over-counts by a byte).
      size -= byteLength(JSON.stringify(list.shift())) + 1;
    }
  }
  json = JSON.stringify(body);
  if (byteLength(json) <= maxBytes) return json;

  // Only the fixed fields are left; usage is the one part that could still be large.
  body.usage = {};
  return JSON.stringify(body);
}

/** Hands `body` to the browser to deliver as the page goes away. Returns false when nothing could be queued. */
export function sendEndBeacon(
  url: string,
  body: string,
  env: {
    sendBeacon?: (url: string, data: string) => boolean;
    fetch?: typeof fetch;
  } = {
    sendBeacon:
      typeof navigator !== "undefined" && "sendBeacon" in navigator
        ? (u, d) => navigator.sendBeacon(u, d)
        : undefined,
    fetch: typeof fetch === "function" ? fetch.bind(globalThis) : undefined,
  },
): boolean {
  // A string body goes out as text/plain, which needs no CORS preflight; a JSON-typed Blob would trigger one.
  try {
    if (env.sendBeacon?.(url, body)) return true;
  } catch {
    /* fall through to fetch */
  }
  try {
    if (!env.fetch) return false;
    env
      .fetch(url, {
        method: "POST",
        body,
        keepalive: true,
        credentials: "omit",
        headers: { "Content-Type": "text/plain;charset=UTF-8" },
      })
      .catch(() => {});
    return true;
  } catch {
    return false;
  }
}
