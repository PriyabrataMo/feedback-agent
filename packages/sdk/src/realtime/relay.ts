/**
 * The agent's call is opened by the API (the relay), never by this page: the API holds the provider's
 * credentials, allows one call per session and hangs it up at the session's deadline. This sends the
 * page's WebRTC offer there and returns the provider's answer.
 */
export function relayExchange(opts: {
  apiBase: string;
  publicKey: string;
  /** From the session answer: a path on the API, or a full URL. */
  connectUrl: string;
  timeoutMs: number;
  markOwn?: (url: string) => void;
}): (offer: string) => Promise<string> {
  return async (offer) => {
    const url = opts.connectUrl.startsWith("/")
      ? opts.apiBase + opts.connectUrl
      : opts.connectUrl;
    opts.markOwn?.(url);
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/sdp",
        "X-Public-Key": opts.publicKey,
      },
      body: offer,
      signal: AbortSignal.timeout(opts.timeoutMs),
    });
    if (!res.ok)
      throw Object.assign(
        new Error(`realtime handshake failed: ${res.status}`),
        { status: res.status },
      );
    return res.text();
  };
}
