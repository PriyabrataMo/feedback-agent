import { createInterface } from "node:readline";
import pkg from "../package.json";

// A stdio <-> streamable-HTTP bridge. All tools live in the API's POST /mcp; this only moves messages.
// stdout carries JSON-RPC lines and nothing else; diagnostics go to stderr.

type Json = Record<string, unknown>;

const TOKEN_RE = /^sbp_[A-Za-z0-9_-]{43}$/;
const token = process.env.SHOWBUG_TOKEN ?? "";
const base = process.env.SHOWBUG_API_URL || "https://api.showbugai.com";
const url = `${base.replace(/\/+$/, "")}/mcp`;

/** Any token-shaped string prints as sbp_…last4. */
const redact = (s: string) =>
  s.replace(/sbp_[A-Za-z0-9_-]{43}/g, (t) => `sbp_…${t.slice(-4)}`);
const log = (s: string) =>
  void process.stderr.write(`showbug-mcp: ${redact(s)}\n`);
// One write per line, so concurrent answers never interleave.
const send = (m: unknown) =>
  void process.stdout.write(`${JSON.stringify(m)}\n`);

const reason = (e: unknown) => {
  const c = (e as { cause?: unknown })?.cause ?? e;
  return String((c as { code?: unknown })?.code ?? (c as Error)?.message ?? c);
};

let protocol: string | undefined; // from the client's initialize, sent on every later request

async function handle(line: string) {
  let message: unknown;
  try {
    message = JSON.parse(line);
  } catch {
    return send({
      jsonrpc: "2.0",
      id: null,
      error: { code: -32700, message: "Parse error" },
    });
  }
  const batch = Array.isArray(message);
  const items = (Array.isArray(message) ? message : [message]).filter(
    (m): m is Json => typeof m === "object" && m !== null,
  );
  // Only requests (id and method) are owed an answer; notifications and client replies are not.
  const ids = items
    .filter((m) => m.id !== undefined && m.method !== undefined)
    .map((m) => m.id);
  const fail = (text: string) => {
    log(text);
    const errors = ids.map((id) => ({
      jsonrpc: "2.0",
      id,
      error: { code: -32000, message: redact(text) },
    }));
    if (errors.length) send(batch ? errors : errors[0]);
  };

  const headers: Record<string, string> = {
    authorization: `Bearer ${token}`,
    "content-type": "application/json",
    accept: "application/json, text/event-stream",
    "user-agent": `showbug-mcp/${pkg.version}`,
  };
  if (protocol) headers["mcp-protocol-version"] = protocol;
  const version = (items.find((m) => m.method === "initialize")?.params as Json)
    ?.protocolVersion;
  if (typeof version === "string") protocol = version;

  let res: Response;
  let body: string;
  try {
    res = await fetch(url, {
      method: "POST",
      headers,
      body: line,
      signal: AbortSignal.timeout(60_000),
    });
    body = await res.text();
  } catch (e) {
    return fail(`cannot reach ${url}: ${reason(e)}`);
  }
  if (res.status === 202 || res.status === 204) return; // accepted, nothing to answer
  if (!res.ok) return fail(describe(res, body));

  const sse = (res.headers.get("content-type") ?? "").includes(
    "text/event-stream",
  );
  let sent = 0;
  for (const payload of sse ? events(body) : [body]) {
    try {
      const message = JSON.parse(payload);
      const chosen = message?.result?.protocolVersion; // only an initialize answer has one
      if (typeof chosen === "string") protocol = chosen; // later requests carry what the server picked
      send(message); // re-serialised: one line, whatever the server's whitespace
      sent++;
    } catch {
      // not JSON: nothing to forward
    }
  }
  if (!sent)
    fail(`the server answered HTTP ${res.status} without a JSON-RPC message`);
}

/** The `data:` payload of each server-sent event. */
const events = (text: string) =>
  text
    .split(/\r?\n\r?\n/)
    .map((block) =>
      block
        .split(/\r?\n/)
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).replace(/^ /, ""))
        .join("\n"),
    )
    .filter(Boolean);

function describe(res: Response, body: string) {
  if (res.status === 401)
    return "the Showbug API token is invalid, expired or revoked (HTTP 401)";
  let detail = "";
  try {
    const e = (JSON.parse(body) as Json).error;
    detail = typeof e === "string" ? e : String((e as Json).message ?? "");
  } catch {
    // not the API's error shape
  }
  const wait = res.headers.get("retry-after");
  return `Showbug API answered HTTP ${res.status}${detail ? `: ${detail}` : ""}${wait ? ` (retry after ${wait}s)` : ""}`;
}

async function main() {
  if (!TOKEN_RE.test(token)) {
    process.stderr.write(
      "showbug-mcp: set SHOWBUG_TOKEN to a Showbug API token (sbp_ followed by 43 characters)\n",
    );
    process.exitCode = 1;
    return;
  }
  process.stdout.on("error", () => {}); // the client went away
  const inflight = new Set<Promise<void>>();
  const lines = createInterface({ input: process.stdin });
  lines.on("line", (line) => {
    if (!line.trim()) return;
    const job: Promise<void> = handle(line)
      .catch((e) => log(`unexpected error: ${reason(e)}`))
      .finally(() => inflight.delete(job));
    inflight.add(job);
  });
  await new Promise((done) => lines.once("close", done));
  await Promise.all(inflight); // stdin closed: finish what is in flight, then exit
}

await main();
