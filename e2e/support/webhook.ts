import { createHmac, timingSafeEqual } from "node:crypto";
import http from "node:http";
import type { AddressInfo } from "node:net";

export type Received = {
  headers: http.IncomingHttpHeaders;
  raw: string;
  /** The parsed event; its shape is the one docs/integrations.md describes, checked by the tests that read it. */
  body: any;
};

/**
 * An endpoint the API can POST webhooks to (the API refuses a private address only in production). The answer
 * is set by the test, so it can make deliveries fail and then recover. A failing answer carries
 * `Retry-After: 1`, which is what lets a failing delivery give up in seconds instead of minutes.
 */
export async function receiver() {
  const received: Received[] = [];
  let status = 200;
  const server = http.createServer((request, response) => {
    const chunks: Buffer[] = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => {
      const raw = Buffer.concat(chunks).toString();
      received.push({ headers: request.headers, raw, body: JSON.parse(raw) });
      response
        .writeHead(status, status >= 400 ? { "Retry-After": "1" } : {})
        .end();
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://127.0.0.1:${port}/hook`,
    received,
    answer(next: number) {
      status = next;
    },
    close: () => new Promise<void>((resolve) => server.close(() => resolve())),
  };
}

export type Receiver = Awaited<ReturnType<typeof receiver>>;

/** What a customer's endpoint runs: the `Showbug-Signature` header is `t=<unix>,v1=<HMAC-SHA256 of "t.body">`. */
export function signatureValid(
  header: string | undefined,
  secret: string,
  raw: string,
): boolean {
  const parts = Object.fromEntries(
    (header ?? "")
      .split(",")
      .map((part) => part.split("=") as [string, string]),
  );
  if (!parts.t || !parts.v1) return false;
  const expected = createHmac("sha256", secret)
    .update(`${parts.t}.${raw}`)
    .digest("hex");
  return (
    expected.length === parts.v1.length &&
    timingSafeEqual(Buffer.from(expected), Buffer.from(parts.v1))
  );
}
