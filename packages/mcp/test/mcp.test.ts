import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { join } from "node:path";
import pkg from "../package.json";

const TOKEN = `sbp_${"abcdefghij".repeat(5).slice(0, 43)}`;
const WRONG = `sbp_${"0123456789".repeat(5).slice(0, 43)}`;

// --- a fake POST /mcp ------------------------------------------------------------------------

type Msg = {
  id?: unknown;
  method?: string;
  params?: { protocolVersion?: string; name?: string };
};
const seen: { headers: Record<string, string>; body: string }[] = [];
beforeEach(() => void (seen.length = 0));

const result = (id: unknown, value: unknown) => ({
  jsonrpc: "2.0",
  id,
  result: value,
});
function reply(m: Msg): unknown {
  if (m.id === undefined) return undefined; // a notification
  switch (m.method) {
    case "initialize":
      return result(m.id, {
        // Like the real server: the client's version if supported, else the newest it knows.
        protocolVersion: ["2025-06-18", "2025-03-26"].includes(
          m.params?.protocolVersion ?? "",
        )
          ? m.params?.protocolVersion
          : "2025-03-26",
        capabilities: { tools: {} },
        serverInfo: { name: "fake", version: "1" },
      });
    case "ping":
      return result(m.id, {});
    case "tools/list":
      return result(m.id, {
        tools: [
          {
            name: "list_projects",
            description: "List projects",
            inputSchema: { type: "object" },
          },
        ],
      });
    case "tools/call":
      return result(m.id, {
        content: [{ type: "text", text: `called ${m.params?.name}` }],
      });
    default:
      return {
        jsonrpc: "2.0",
        id: m.id,
        error: { code: -32601, message: "Method not found" },
      };
  }
}

const server = Bun.serve({
  port: 0,
  async fetch(req) {
    const body = await req.text();
    if (new URL(req.url).pathname !== "/mcp" || req.method !== "POST")
      return new Response("not found", { status: 404 });
    seen.push({ headers: Object.fromEntries(req.headers), body });
    if (req.headers.get("authorization") !== `Bearer ${TOKEN}`)
      return Response.json(
        {
          error: {
            code: "unauthenticated",
            message: "The token is invalid, expired or revoked.",
          },
        },
        { status: 401 },
      );
    const message = JSON.parse(body);
    if (Array.isArray(message)) {
      const answers = message.map(reply).filter((a) => a !== undefined);
      return answers.length
        ? Response.json(answers)
        : new Response(null, { status: 202 });
    }
    switch (message.method) {
      case "test/sse":
        return new Response(
          `event: message\ndata: ${JSON.stringify(result(message.id, "streamed"))}\n\n`,
          {
            headers: { "content-type": "text/event-stream" },
          },
        );
      case "test/slow":
        await Bun.sleep(300);
        return Response.json(result(message.id, "slow"));
      case "test/leak":
        return Response.json(
          { error: { code: "internal", message: `failed for ${TOKEN}` } },
          { status: 500 },
        );
      case "test/limited":
        return Response.json(
          { error: { code: "rate_limited", message: "Too many requests." } },
          { status: 429, headers: { "retry-after": "7" } },
        );
      case "test/empty":
        return new Response("", {
          headers: { "content-type": "application/json" },
        });
    }
    const answer = reply(message);
    return answer === undefined
      ? new Response(null, { status: 202 })
      : Response.json(answer);
  },
});
afterAll(() => server.stop(true));

// --- the bridge as a process -----------------------------------------------------------------

// `bun run build && SHOWBUG_TEST_NODE=1 bun test` runs everything below against dist/mcp.js under Node.
const root = join(import.meta.dir, "..");
const entry =
  process.env.SHOWBUG_TEST_NODE === "1"
    ? ["node", join(root, "dist/mcp.js")]
    : [process.execPath, join(root, "src/mcp.ts")];
const apiUrl = `http://127.0.0.1:${server.port}`;

function bridge(env: Record<string, string> = {}) {
  const p = Bun.spawn(entry, {
    env: {
      PATH: process.env.PATH ?? "",
      SHOWBUG_TOKEN: TOKEN,
      SHOWBUG_API_URL: apiUrl,
      ...env,
    },
    stdin: "pipe",
    stdout: "pipe",
    stderr: "pipe",
  });
  const reader = p.stdout.getReader();
  const decoder = new TextDecoder();
  const stderr = new Response(p.stderr).text();
  let buffer = "";
  return {
    p,
    send(m: unknown) {
      p.stdin.write(`${typeof m === "string" ? m : JSON.stringify(m)}\n`);
      p.stdin.flush();
    },
    /** The next line on stdout, parsed. */
    async next() {
      while (!buffer.includes("\n")) {
        const { done, value } = await reader.read();
        if (done) throw new Error(`stdout closed; stderr: ${await stderr}`);
        buffer += decoder.decode(value, { stream: true });
      }
      const i = buffer.indexOf("\n");
      const line = buffer.slice(0, i);
      buffer = buffer.slice(i + 1);
      return JSON.parse(line);
    },
    /** Close stdin, let the process finish, and return everything it did not hand out yet. */
    async close() {
      p.stdin.end();
      const code = await p.exited;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value);
      }
      return { code, stdout: buffer, stderr: await stderr };
    },
  };
}

const initialize = (id: number) => ({
  jsonrpc: "2.0",
  id,
  method: "initialize",
  params: {
    protocolVersion: "2025-06-18",
    capabilities: {},
    clientInfo: { name: "test", version: "0" },
  },
});
const bySeenMethod = (method: string) =>
  seen.find((s) => JSON.parse(s.body).method === method)!;

describe("the round trip", () => {
  test("initialize, tools/list and tools/call, with the bearer token and protocol version forwarded", async () => {
    const b = bridge();
    b.send(initialize(1));
    expect((await b.next()).result.protocolVersion).toBe("2025-06-18");
    b.send({ jsonrpc: "2.0", method: "notifications/initialized" });
    const list = { jsonrpc: "2.0", id: 2, method: "tools/list" };
    b.send(list);
    expect((await b.next()).result.tools[0].name).toBe("list_projects");
    b.send({
      jsonrpc: "2.0",
      id: 3,
      method: "tools/call",
      params: { name: "list_projects", arguments: {} },
    });
    expect(await b.next()).toEqual({
      jsonrpc: "2.0",
      id: 3,
      result: { content: [{ type: "text", text: "called list_projects" }] },
    });
    const end = await b.close();
    expect([end.code, end.stdout, end.stderr]).toEqual([0, "", ""]);

    expect(seen).toHaveLength(4);
    for (const s of seen) {
      expect(s.headers.authorization).toBe(`Bearer ${TOKEN}`);
      expect(s.headers["content-type"]).toBe("application/json");
      expect(s.headers.accept).toBe("application/json, text/event-stream");
      expect(s.headers["user-agent"]).toBe(`showbug-mcp/${pkg.version}`);
    }
    // The version is learned from initialize, so it rides on every later request.
    expect(
      bySeenMethod("initialize").headers["mcp-protocol-version"],
    ).toBeUndefined();
    for (const m of ["notifications/initialized", "tools/list", "tools/call"])
      expect(bySeenMethod(m).headers["mcp-protocol-version"]).toBe(
        "2025-06-18",
      );
    // The message is forwarded as it came, not rebuilt.
    expect(bySeenMethod("tools/list").body).toBe(JSON.stringify(list));
  });

  test("later requests carry the version the server chose, not the one the client asked for", async () => {
    const b = bridge();
    const asked = initialize(1);
    asked.params.protocolVersion = "2099-01-01"; // newer than the server knows
    b.send(asked);
    expect((await b.next()).result.protocolVersion).toBe("2025-03-26");
    b.send({ jsonrpc: "2.0", id: 2, method: "tools/list" });
    await b.next();
    await b.close();
    expect(bySeenMethod("tools/list").headers["mcp-protocol-version"]).toBe(
      "2025-03-26",
    );
  });

  test("a notification produces no stdout", async () => {
    const b = bridge();
    b.send({ jsonrpc: "2.0", method: "notifications/initialized" });
    const end = await b.close();
    expect([end.code, end.stdout, end.stderr]).toEqual([0, "", ""]);
    expect(seen).toHaveLength(1);
  });

  test("a batch goes in as one array and comes back as one line", async () => {
    const b = bridge();
    b.send([
      { jsonrpc: "2.0", id: 1, method: "tools/list" },
      { jsonrpc: "2.0", method: "notifications/initialized" },
      { jsonrpc: "2.0", id: 2, method: "ping" },
    ]);
    const answers = await b.next();
    expect(answers.map((a: { id: number }) => a.id)).toEqual([1, 2]);
    expect(seen).toHaveLength(1);
    expect(Array.isArray(JSON.parse(seen[0].body))).toBe(true);
    // A batch of notifications is accepted with nothing to say.
    b.send([{ jsonrpc: "2.0", method: "notifications/initialized" }]);
    expect(await b.close()).toMatchObject({ code: 0, stdout: "" });
  });

  test("a server-sent event stream becomes one stdout line per event", async () => {
    const b = bridge();
    b.send({ jsonrpc: "2.0", id: 9, method: "test/sse" });
    expect(await b.next()).toEqual({
      jsonrpc: "2.0",
      id: 9,
      result: "streamed",
    });
    expect((await b.close()).code).toBe(0);
  });

  test("requests run concurrently, and every stdout line stays a whole message", async () => {
    const b = bridge();
    b.send({ jsonrpc: "2.0", id: "slow", method: "test/slow" });
    b.send({ jsonrpc: "2.0", id: "fast", method: "ping" });
    expect((await b.next()).id).toBe("fast"); // not held up by the slow one
    expect((await b.next()).id).toBe("slow");
    for (let id = 1; id <= 30; id++)
      b.send({ jsonrpc: "2.0", id, method: "tools/list" });
    const ids: number[] = [];
    for (let i = 0; i < 30; i++) ids.push((await b.next()).id);
    expect(ids.sort((a, z) => a - z)).toEqual(
      Array.from({ length: 30 }, (_, i) => i + 1),
    );
    expect((await b.close()).code).toBe(0);
  });

  test("a trailing slash on SHOWBUG_API_URL is dropped", async () => {
    const b = bridge({ SHOWBUG_API_URL: `${apiUrl}/` });
    b.send({ jsonrpc: "2.0", id: 1, method: "ping" });
    expect((await b.next()).result).toEqual({});
    await b.close();
  });
});

describe("failures become JSON-RPC errors, and the bridge keeps running", () => {
  test("a 401 answers the request with an error that names the token problem", async () => {
    const b = bridge({ SHOWBUG_TOKEN: WRONG });
    b.send({ jsonrpc: "2.0", id: "abc", method: "tools/list" });
    const r = await b.next();
    expect(r).toMatchObject({
      jsonrpc: "2.0",
      id: "abc",
      error: { code: -32000 },
    });
    expect(r.error.message).toMatch(/invalid, expired or revoked/);
    // ...but a notification has nobody to answer to.
    b.send({ jsonrpc: "2.0", method: "notifications/initialized" });
    const end = await b.close();
    expect([end.code, end.stdout]).toEqual([0, ""]);
    expect(end.stderr).toContain("invalid, expired or revoked");
    expect(end.stderr + JSON.stringify(r)).not.toContain(WRONG);
  });

  test("a batch with a 401 gets one error per request", async () => {
    const b = bridge({ SHOWBUG_TOKEN: WRONG });
    b.send([
      { jsonrpc: "2.0", id: 1, method: "tools/list" },
      { jsonrpc: "2.0", method: "notifications/initialized" },
      { jsonrpc: "2.0", id: 2, method: "ping" },
    ]);
    const r = await b.next();
    expect(
      r.map((e: { id: number; error: { code: number } }) => [
        e.id,
        e.error.code,
      ]),
    ).toEqual([
      [1, -32000],
      [2, -32000],
    ]);
    await b.close();
  });

  test("an unreachable server is an error for the request, and the process stays alive", async () => {
    const b = bridge({ SHOWBUG_API_URL: "http://127.0.0.1:1" });
    b.send({ jsonrpc: "2.0", id: 1, method: "tools/list" });
    const first = await b.next();
    expect(first).toMatchObject({ id: 1, error: { code: -32000 } });
    expect(first.error.message).toContain("cannot reach");
    expect(b.p.exitCode).toBeNull();
    b.send({ jsonrpc: "2.0", id: 2, method: "tools/list" });
    expect((await b.next()).id).toBe(2);
    expect((await b.close()).code).toBe(0);
  });

  test("HTTP errors carry the API's message; rate limits say when to retry", async () => {
    const b = bridge();
    b.send({ jsonrpc: "2.0", id: 1, method: "test/limited" });
    const limited = (await b.next()).error.message;
    expect(limited).toContain("429");
    expect(limited).toContain("Too many requests.");
    expect(limited).toContain("retry after 7s");
    b.send({ jsonrpc: "2.0", id: 2, method: "test/empty" });
    expect((await b.next()).error.message).toContain(
      "without a JSON-RPC message",
    );
    await b.close();
  });

  test("a line that is not JSON gets a parse error and does not stop the bridge", async () => {
    const b = bridge();
    b.send("this is not json");
    expect(await b.next()).toEqual({
      jsonrpc: "2.0",
      id: null,
      error: { code: -32700, message: "Parse error" },
    });
    b.send({ jsonrpc: "2.0", id: 1, method: "ping" });
    expect((await b.next()).id).toBe(1);
    expect(seen).toHaveLength(1); // the junk never reached the server
    await b.close();
  });
});

describe("the token", () => {
  test("a missing or malformed SHOWBUG_TOKEN exits 1 with one line on stderr and nothing on stdout", async () => {
    for (const SHOWBUG_TOKEN of ["", "nope", `dbt_${"a".repeat(43)}`]) {
      const p = Bun.spawn(entry, {
        env: {
          PATH: process.env.PATH ?? "",
          SHOWBUG_TOKEN,
          SHOWBUG_API_URL: apiUrl,
        },
        stdin: "ignore",
        stdout: "pipe",
        stderr: "pipe",
      });
      const [out, err, code] = await Promise.all([
        new Response(p.stdout).text(),
        new Response(p.stderr).text(),
        p.exited,
      ]);
      expect([code, out]).toEqual([1, ""]);
      expect(err).toMatch(/^showbug-mcp: set SHOWBUG_TOKEN .*\n$/);
      expect(err).not.toContain("nope");
    }
    expect(seen).toHaveLength(0);
  });

  test("a token echoed by the server is masked, and never reaches stdout or stderr", async () => {
    const b = bridge();
    b.send({ jsonrpc: "2.0", id: 1, method: "test/leak" });
    const r = await b.next();
    expect(r.error.message).toContain(`failed for sbp_…${TOKEN.slice(-4)}`);
    const end = await b.close();
    expect(end.stdout + end.stderr + JSON.stringify(r)).not.toContain(TOKEN);
  });
});
