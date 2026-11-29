import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { SCOPES, browserCommand, effective, parseScopes } from "../src/login";
import { DEFAULT_SCOPES, DEVICE_CODE, ME, OTHER_TOKEN, TOKEN } from "./fake-api";
import { kit } from "./kit";

const { fake, sb, config } = kit();
const SIGNED_OUT = { SHOWBUG_TOKEN: "", SHOWBUG_ORG: "" };
const peek = () => fake.seen.map((s) => `${s.method} ${s.path.replace("/api/v1", "")}`);

describe("login in the browser (device code)", () => {
  test("asks for a code, shows it, polls at the server's interval, then saves the token", async () => {
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(0);
    expect(peek()).toEqual([
      "POST /device/code",
      "POST /device/token",
      "POST /device/token",
      "GET /me",
    ]);
    // Nothing is sent to the sign-in endpoints that is not needed: no credential, only what was asked for.
    const [ask, poll1, poll2, me] = fake.seen;
    expect(ask.headers.authorization).toBeUndefined();
    expect(poll1.headers.authorization).toBeUndefined();
    // read-only is the default: no list is sent, the API grants every read scope it has
    expect(ask.body).toEqual({
      clientName: expect.stringMatching(/^showbug CLI on /),
    });
    expect(poll1.body).toEqual({ deviceCode: DEVICE_CODE });
    expect(poll2.body).toEqual(poll1.body);
    expect(me.headers.authorization).toBe(`Bearer ${TOKEN}`);
    // a whole interval before each poll, the first one included
    expect(r.sleeps).toEqual([5000, 5000]);
    // what a person needs, on stderr: the link, the code, and what is being asked for
    expect(r.err).toContain("https://app.example.test/device?code=ABCD-EFGH");
    expect(r.err).toContain("ABCD-EFGH");
    for (const scope of DEFAULT_SCOPES) expect(r.err).toContain(scope);
    expect(r.out).toContain("Jane Doe <jane@acme.com>");
    expect(r.out).toContain("saved:");
    expect(r.opened).toEqual(["https://app.example.test/device?code=ABCD-EFGH"]);
    expect(JSON.parse(readFileSync(config(), "utf8"))).toEqual({
      apiUrl: fake.url,
      token: TOKEN,
      org: "org_1",
    });
    expect(statSync(config()).mode & 0o777).toBe(0o600);
  });

  test("the default is read-only; --scopes takes a preset or a list, --name and --expires-days go along", async () => {
    await sb(["login", "--scopes", "developer", "--name", "my laptop", "--expires-days", "90"], {
      env: SIGNED_OUT,
    });
    expect(fake.device.requests[0]).toEqual({
      clientName: "my laptop",
      scopes: [
        "projects:read",
        "projects:write",
        "keys:read",
        "keys:write",
        "integrations:read",
        "integrations:write",
        "sessions:read",
      ],
      expiresInDays: 90,
    });
    fake.reset();
    await sb(["login", "--scopes", "org:read, sessions:read"], { env: SIGNED_OUT });
    expect((fake.device.requests[0] as { scopes: string[] }).scopes).toEqual([
      "org:read",
      "sessions:read",
    ]);
  });

  test("a long client name is cut to what the API takes", async () => {
    await sb(["login", "--name", "x".repeat(200)], { env: SIGNED_OUT });
    expect((fake.device.requests[0] as { clientName: string }).clientName).toHaveLength(60);
  });

  test("--no-browser only prints the link", async () => {
    const r = await sb(["login", "--no-browser"], { env: SIGNED_OUT });
    expect(r.opened).toEqual([]);
    expect(r.err).toContain("https://app.example.test/device?code=ABCD-EFGH");
  });

  test("a link that is not a web page is never opened", async () => {
    fake.device.complete = "file:///etc/passwd";
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(0);
    expect(r.opened).toEqual([]);
  });

  test("a link is opened as the address it parses to, with no space or quote in it", async () => {
    fake.device.complete = 'https://app.example.test/device?code=A B"&calc';
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.opened).toEqual(["https://app.example.test/device?code=A%20B%22&calc"]);
  });

  test("a link that keeps a quote (in its host) is never opened: it could split the browser's command line", async () => {
    fake.device.complete = 'https://a"b.example.test/device';
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(0);
    expect(r.opened).toEqual([]);
  });

  test("the browser is started without a shell, so an & in the link runs nothing", () => {
    const url = "https://app.example.test/device?code=A&calc";
    expect(browserCommand("win32", url)).toEqual(["rundll32", "url.dll,FileProtocolHandler", url]);
    expect(browserCommand("darwin", url)).toEqual(["open", url]);
    expect(browserCommand("linux", url)).toEqual(["xdg-open", url]);
  });

  test("--json: one JSON line for the code on stderr, the result on stdout", async () => {
    const r = await sb(["login", "--json"], { env: SIGNED_OUT });
    expect(r.code).toBe(0);
    const lines = r.err.trim().split("\n");
    expect(lines).toHaveLength(1);
    expect(JSON.parse(lines[0])).toEqual({
      event: "device_code",
      verificationUri: "https://app.example.test/device",
      verificationUriComplete: "https://app.example.test/device?code=ABCD-EFGH",
      userCode: "ABCD-EFGH",
      expiresIn: 600,
      interval: 5,
      scopes: DEFAULT_SCOPES,
    });
    expect(JSON.parse(r.out)).toEqual(ME);
  });

  test("slow_down makes it wait five seconds longer from then on", async () => {
    fake.device.script = ["slow_down", "pending", "ok"];
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(0);
    expect(r.sleeps).toEqual([5000, 10_000, 10_000]);
  });

  test("denied in the browser is an auth error and saves nothing", async () => {
    fake.device.script = ["pending", "denied"];
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(3);
    expect(r.err).toContain("denied");
    expect(r.err).toContain("(access_denied)");
    expect(existsSync(config())).toBe(false);
  });

  test("a code the server says expired is an auth error that says to start again", async () => {
    fake.device.script = ["expired"];
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(3);
    expect(r.err).toContain("run `showbug login` again");
    expect(existsSync(config())).toBe(false);
  });

  test("it stops by itself when the code's lifetime is over, polling only that long", async () => {
    fake.device.script = ["pending"];
    fake.device.expiresIn = 20;
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(3);
    expect(r.err).toContain("(expired_token)");
    expect(r.sleeps).toEqual([5000, 5000, 5000, 5000]);
  });

  test("an API that does not speak the flow is a clear error, not a hang", async () => {
    fake.device.broken = true;
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(1);
    expect(r.err).toContain("(bad_response)");
    expect(r.sleeps).toEqual([]);
  });

  test("a poll that fails to reach the API is retried, not fatal", async () => {
    fake.faults.push({ match: "POST /api/v1/device/token", status: 503 });
    const r = await sb(["login"], { env: SIGNED_OUT });
    expect(r.code).toBe(0);
    expect(peek().filter((l) => l === "POST /device/token").length).toBeGreaterThanOrEqual(2);
  });

  test("a bad --scopes or --expires-days is a usage error before anything is sent", async () => {
    for (const args of [
      ["--scopes", " , "],
      ["--expires-days", "0"],
      ["--expires-days", "366"],
      ["--expires-days", "soon"],
    ]) {
      const r = await sb(["login", ...args], { env: SIGNED_OUT });
      expect([args.join(" "), r.code]).toEqual([args.join(" "), 2]);
    }
    expect(fake.seen).toHaveLength(0);
  });

  test("an unknown scope is for the API to name, and nothing is polled", async () => {
    const r = await sb(["login", "--scopes", "nope:read"], { env: SIGNED_OUT });
    expect(r.code).toBe(1);
    expect(r.err).toContain("(invalid_scopes)");
    expect(r.sleeps).toEqual([]);
    const j = await sb(["login", "--scopes", "nope:read", "--json"], { env: SIGNED_OUT });
    expect(JSON.parse(j.err).error).toMatchObject({ code: "invalid_scopes", status: 422 });
  });
});

describe("login by pasting a token", () => {
  test("--token, SHOWBUG_TOKEN and --stdin never start the browser flow", async () => {
    for (const [args, o] of [
      [["--token", TOKEN], { env: SIGNED_OUT }],
      [[], { env: { SHOWBUG_TOKEN: TOKEN, SHOWBUG_ORG: "" } }],
      [["--stdin"], { env: SIGNED_OUT, stdin: `${TOKEN}\nignored\n` }],
    ] as const) {
      fake.seen.length = 0;
      const r = await sb(["login", ...args], o);
      expect([args, r.code]).toEqual([args, 0]);
      expect(peek()).toEqual(["GET /me"]);
      expect(r.sleeps).toEqual([]);
      expect(JSON.parse(readFileSync(config(), "utf8")).token).toBe(TOKEN);
    }
  });

  test("a token the API refuses is not saved", async () => {
    const r = await sb(["login", "--token", OTHER_TOKEN]);
    expect(r.code).toBe(3);
    expect(existsSync(config())).toBe(false);
  });
});

describe("scopes", () => {
  test("presets are the dashboard's: read-only, developer, full", () => {
    expect(parseScopes(undefined)).toBeUndefined(); // the API's default
    expect(parseScopes("read-only")).toBeUndefined();
    expect(parseScopes("Full")).toEqual(SCOPES);
    expect(parseScopes("developer")).not.toContain("members:write");
    expect(parseScopes("developer")).toContain("keys:write");
    expect(parseScopes("developer")).toContain("sessions:read");
    expect(parseScopes("a:read,b:write")).toEqual(["a:read", "b:write"]);
  });

  test("the list matches the API's own (apps/api/app/tenancy/scopes.py)", () => {
    const file = join(import.meta.dir, "../../../apps/api/app/tenancy/scopes.py");
    if (!existsSync(file)) return; // the package on its own, outside the repository
    const known = [
      ...readFileSync(file, "utf8").matchAll(/^\s+"([a-z]+:(?:read|write))":/gm),
    ].map((m) => m[1]);
    expect(known.length).toBeGreaterThan(5);
    expect([...SCOPES].sort()).toEqual([...known].sort());
  });

  test("a write scope is shown with the read it implies", () => {
    expect(effective(["projects:write", "sessions:read"])).toEqual([
      "projects:read",
      "projects:write",
      "sessions:read",
    ]);
  });

  test("whoami shows the effective scopes and the links, and --json is untouched", async () => {
    fake.me = { ...ME, token: { ...ME.token, scopes: ["projects:write"] } };
    const r = await sb(["whoami"]);
    expect(r.out).toMatch(/scopes:\s+projects:read, projects:write/);
    expect(r.out).toMatch(/dashboard:\s+https:\/\/app\.example\.test/);
    expect(r.out).toMatch(/api:\s+https:\/\/api\.example\.test/);
    expect(r.out).toMatch(/docs:\s+https:\/\/app\.example\.test\/docs/);
    expect(r.out).toMatch(/loader:\s+https:\/\/app\.example\.test\/sdk\/loader\.js/);
    expect(JSON.parse((await sb(["whoami", "--json"])).out).token.scopes).toEqual([
      "projects:write",
    ]);
  });
});

describe("login without a terminal", () => {
  test("a token piped in is saved; with nothing piped the browser flow runs", async () => {
    const piped = await sb(["login"], { env: SIGNED_OUT, stdin: `${TOKEN}\n` });
    expect(piped.code).toBe(0);
    expect(peek()).toEqual(["GET /me"]);
    fake.reset();
    const none = await sb(["login", "--no-browser"], { env: SIGNED_OUT });
    expect(none.code).toBe(0);
    expect(peek()[0]).toBe("POST /device/code");
  });

  test("--paste needs a terminal", async () => {
    const r = await sb(["login", "--paste"], { env: SIGNED_OUT });
    expect(r.code).toBe(2);
    expect(fake.seen).toHaveLength(0);
  });

  test("the device code never reaches the output", async () => {
    for (const args of [["login"], ["login", "--json"]]) {
      const r = await sb(args, { env: SIGNED_OUT });
      expect(r.out + r.err).not.toContain(DEVICE_CODE);
    }
  });
});
