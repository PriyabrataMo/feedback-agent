import {
  afterAll,
  afterEach,
  beforeEach,
  describe,
  expect,
  test,
} from "bun:test";
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import pkg from "../package.json";
import { commands, type Io } from "../src/commands";
import { DEFAULT_API_URL, settings } from "../src/config";
import { run } from "../src/main";
import { ME, OTHER_TOKEN, TOKEN, fakeApi, type Seen } from "./fake-api";

const fake = fakeApi();
let home = "";
beforeEach(() => {
  fake.reset();
  home = mkdtempSync(join(tmpdir(), "showbug-cli-"));
});
afterEach(() => rmSync(home, { recursive: true, force: true }));
afterAll(() => fake.stop());

const CONFIG = () => join(home, "showbug", "config.json");
const saveFile = (cfg: object) => {
  mkdirSync(join(home, "showbug"), { recursive: true });
  writeFileSync(CONFIG(), JSON.stringify(cfg));
};
const line = (s: Seen) => `${s.method} ${s.path.replace("/api/v1", "")}`;

type Opts = {
  env?: Record<string, string>;
  stdin?: string;
  tty?: boolean;
  answers?: string[];
};

/** Runs the CLI in-process against the fake API; sleeps are recorded, not waited for. */
async function sb(args: string[], o: Opts = {}) {
  const out: string[] = [];
  const err: string[] = [];
  const sleeps: number[] = [];
  const asked: { prompt: string; hidden?: boolean }[] = [];
  const io: Io = {
    env: {
      HOME: home,
      XDG_CONFIG_HOME: home,
      SHOWBUG_TOKEN: TOKEN,
      SHOWBUG_API_URL: fake.url,
      SHOWBUG_ORG: "org_1",
      ...o.env,
    },
    out: (s) => void out.push(s),
    err: (s) => void err.push(s),
    tty: !!o.tty,
    readStdin: async () => o.stdin ?? "",
    ask: async (prompt, hidden) => {
      asked.push({ prompt, hidden });
      return o.answers?.shift() ?? "";
    },
    sleep: async (ms) => void sleeps.push(ms),
    cwd: home,
    open: () => {},
  };
  const code = await run(args, io);
  const r = { code, out: out.join(""), err: err.join(""), sleeps, asked };
  expect(r.out + r.err).not.toContain(TOKEN); // no command may ever print the token
  return r;
}

describe("login, logout, whoami", () => {
  test("login checks the token with /me, then saves a private config", async () => {
    const r = await sb(["login", "--token", TOKEN], {
      env: { SHOWBUG_TOKEN: "", SHOWBUG_ORG: "" },
    });
    expect(r.code).toBe(0);
    expect(fake.seen.map(line)).toEqual(["GET /me"]);
    expect(fake.seen[0].headers.authorization).toBe(`Bearer ${TOKEN}`);
    expect(JSON.parse(readFileSync(CONFIG(), "utf8"))).toEqual({
      apiUrl: fake.url,
      token: TOKEN,
      org: "org_1",
    });
    expect(statSync(CONFIG()).mode & 0o777).toBe(0o600);
    expect(statSync(join(home, "showbug")).mode & 0o777).toBe(0o700);
    for (const text of [
      "Jane Doe <jane@acme.com>",
      "Acme (org_1), role admin",
      "projects:read, projects:write",
      "2027-01-01T00:00:00Z",
    ])
      expect(r.out).toContain(text);
  });

  test("login --json prints /me as the API sent it", async () => {
    const r = await sb(["login", "--token", TOKEN, "--json"]);
    expect(JSON.parse(r.out)).toEqual(ME);
  });

  test("login reads one line from stdin when no token is given", async () => {
    const r = await sb(["login"], {
      env: { SHOWBUG_TOKEN: "" },
      stdin: `${TOKEN}\nignored\n`,
    });
    expect(r.code).toBe(0);
    expect(JSON.parse(readFileSync(CONFIG(), "utf8")).token).toBe(TOKEN);
  });

  test("login --paste on a terminal prompts without echo", async () => {
    const r = await sb(["login", "--paste"], {
      env: { SHOWBUG_TOKEN: "" },
      tty: true,
      answers: [TOKEN],
    });
    expect(r.code).toBe(0);
    expect(r.asked).toEqual([
      { prompt: expect.stringContaining("token"), hidden: true },
    ]);
  });

  test("a token of the wrong shape is rejected without a network call", async () => {
    for (const args of [
      ["--token", "sbp_short"],
      ["--token", `dbt_${"a".repeat(43)}`],
      ["--stdin"],
    ]) {
      const r = await sb(["login", ...args], { env: { SHOWBUG_TOKEN: "" } });
      expect(r.code).toBe(2);
      expect(r.err).toMatch(/^error: .+ \(usage\)\n$/);
    }
    expect(fake.seen).toHaveLength(0);
    expect(existsSync(CONFIG())).toBe(false);
  });

  test("a token the API refuses is not saved", async () => {
    const r = await sb(["login", "--token", OTHER_TOKEN]);
    expect(r.code).toBe(3);
    expect(r.err).toContain("(unauthenticated)");
    expect(r.out + r.err).not.toContain(OTHER_TOKEN);
    expect(existsSync(CONFIG())).toBe(false);
  });

  test("logout deletes the token and keeps the API URL; commands then say not logged in", async () => {
    await sb(["login", "--token", TOKEN]);
    const out = await sb(["logout"]);
    expect(out.out).toBe("logged out\n");
    expect(JSON.parse(readFileSync(CONFIG(), "utf8"))).toEqual({
      apiUrl: fake.url,
    });
    expect((await sb(["logout"])).out).toBe("no saved token\n");
    const r = await sb(["projects", "list"], {
      env: { SHOWBUG_TOKEN: "", SHOWBUG_ORG: "" },
    });
    expect(r.code).toBe(3);
    expect(r.err).toContain("(config)");
  });

  test("whoami prints who the token acts as; --json is the body", async () => {
    const r = await sb(["whoami"]);
    expect(r.code).toBe(0);
    expect(r.out).toContain("Jane Doe <jane@acme.com>");
    expect(r.out).toContain("ci-bot (tok_1)");
    const j = await sb(["whoami", "--json"]);
    expect(JSON.parse(j.out)).toEqual(ME);
    expect(j.out.trim().split("\n")).toHaveLength(1);
  });
});

describe("projects", () => {
  test("list prints an aligned table", async () => {
    const r = await sb(["projects", "list"]);
    expect(r.out).toBe(
      "ID     NAME  STATUS  ORIGINS\nprj_1  Demo  active  https://demo.test\n",
    );
  });

  test("list --json is the API body, on one line", async () => {
    const r = await sb(["projects", "list", "--json"]);
    expect(JSON.parse(r.out)).toEqual({
      projects: [...fake.projects.values()],
    });
    expect(r.out.trim().split("\n")).toHaveLength(1);
  });

  test("get shows nested keys as a table", async () => {
    const r = await sb(["projects", "get", "prj_1"]);
    expect(r.out).toContain("name:");
    expect(r.out).toMatch(/allowedOrigins:\s+https:\/\/demo\.test/);
    expect(r.out).toMatch(/keys:\n\s+ID\s+PUBLICKEY[\s\S]*key_1\s+pk_demo/);
  });

  test("create sends the bearer token, a JSON body, a user agent and an Idempotency-Key", async () => {
    const r = await sb([
      "projects",
      "create",
      "Shop",
      "--origin",
      "https://a.test",
      "--origin",
      "https://b.test",
    ]);
    expect(r.code).toBe(0);
    const [call] = fake.seen;
    expect(line(call)).toBe("POST /orgs/org_1/projects");
    expect(call.headers.authorization).toBe(`Bearer ${TOKEN}`);
    expect(call.headers["content-type"]).toBe("application/json");
    expect(call.headers["user-agent"]).toBe(`showbug-cli/${pkg.version}`);
    expect(call.headers["idempotency-key"]).toMatch(/^[0-9a-f-]{36}$/);
    expect(call.body).toEqual({
      name: "Shop",
      allowedOrigins: ["https://a.test", "https://b.test"],
    });
    expect(r.out).toContain("Shop");
  });

  test("update sends only the fields that were passed", async () => {
    const r = await sb([
      "projects",
      "update",
      "prj_1",
      "--name",
      "Renamed",
      "--review-required",
      "true",
      "--limit",
      "max_session_seconds=120",
    ]);
    expect(r.code).toBe(0);
    expect(fake.seen[0].body).toEqual({
      name: "Renamed",
      reviewRequired: true,
      limits: { max_session_seconds: 120 },
    });
    expect(fake.seen[0].headers["idempotency-key"]).toBeUndefined();
  });

  test("update with nothing to change, or a bad value, is a usage error before any request", async () => {
    for (const args of [
      ["update", "prj_1"],
      ["update", "prj_1", "--review-required", "maybe"],
      ["update", "prj_1", "--limit", "max_session_seconds=lots"],
    ]) {
      const r = await sb(["projects", ...args], { env: { SHOWBUG_ORG: "" } });
      expect([args.join(" "), r.code]).toEqual([args.join(" "), 2]);
    }
    expect(fake.seen).toHaveLength(0);
  });
});

describe("idempotency and retries", () => {
  test("a create retried after a lost 503 reuses the same key and makes one project", async () => {
    fake.faults.push({
      match: "POST /api/v1/orgs/org_1/projects",
      status: 503,
      headers: { "retry-after": "0" },
    });
    const r = await sb(["projects", "create", "Once"]);
    expect(r.code).toBe(0);
    const posts = fake.seen.filter((s) => s.method === "POST");
    expect(posts).toHaveLength(2);
    expect(posts[0].headers["idempotency-key"]).toBeTruthy();
    expect(posts[1].headers["idempotency-key"]).toBe(
      posts[0].headers["idempotency-key"],
    );
    expect(
      [...fake.projects.values()].filter((p) => p.name === "Once"),
    ).toHaveLength(1);
    expect(r.err).toContain("retrying in 0s (HTTP 503)");
  });

  test("--idempotency-key is sent as given", async () => {
    await sb(["projects", "create", "X", "--idempotency-key", "mine-1"]);
    expect(fake.seen[0].headers["idempotency-key"]).toBe("mine-1");
  });

  test("a POST without a key is not retried; with a key it is", async () => {
    const post = [
      "api",
      "POST",
      "/orgs/{org}/projects",
      "--data",
      '{"name":"x"}',
    ];
    fake.faults.push({
      match: "POST /api/v1/orgs/org_1/projects",
      status: 503,
    });
    const bare = await sb(post);
    expect(bare.code).toBe(1);
    expect(bare.err).toContain("(unavailable)");
    expect(fake.seen).toHaveLength(1);
    expect(bare.sleeps).toEqual([]);

    fake.seen.length = 0;
    fake.faults.push({
      match: "POST /api/v1/orgs/org_1/projects",
      status: 503,
    });
    const keyed = await sb([...post, "--idempotency-key", "k-1"]);
    expect(keyed.code).toBe(0);
    expect(fake.seen).toHaveLength(2);
  });

  test("a 429 with Retry-After is retried after that long", async () => {
    fake.faults.push({
      match: "GET /api/v1/orgs/org_1/projects",
      status: 429,
      headers: { "retry-after": "2" },
    });
    const r = await sb(["projects", "list"]);
    expect(r.code).toBe(0);
    expect(r.sleeps).toEqual([2000]);
    expect(fake.seen).toHaveLength(2);
    expect(r.err).toContain("retrying in 2s (HTTP 429)");
  });

  test("Retry-After is capped at 30 seconds", async () => {
    fake.faults.push({
      match: "GET /api/v1/orgs/org_1/projects",
      status: 429,
      headers: { "retry-after": "120" },
    });
    expect((await sb(["projects", "list"])).sleeps).toEqual([30_000]);
  });

  test("it gives up after 3 retries and reports the API error", async () => {
    for (let i = 0; i < 4; i++)
      fake.faults.push({
        match: "GET /api/v1/orgs/org_1/projects",
        status: 429,
      });
    const r = await sb(["projects", "list"]);
    expect(r.code).toBe(1);
    expect(r.err).toContain("(rate_limited)");
    expect(fake.seen).toHaveLength(4);
    expect(r.sleeps).toEqual([500, 1000, 2000]);
  });

  test("--json keeps stderr clean while it retries", async () => {
    fake.faults.push({
      match: "GET /api/v1/orgs/org_1/projects",
      status: 503,
      headers: { "retry-after": "0" },
    });
    const r = await sb(["projects", "list", "--json"]);
    expect([r.code, r.err]).toEqual([0, ""]);
  });
});

describe("keys and origins", () => {
  test("keys create sends the label and a fresh Idempotency-Key", async () => {
    const r = await sb(["keys", "create", "prj_1", "--label", "web"]);
    expect(r.code).toBe(0);
    expect(line(fake.seen[0])).toBe("POST /orgs/org_1/projects/prj_1/keys");
    expect(fake.seen[0].body).toEqual({ label: "web" });
    expect(fake.seen[0].headers["idempotency-key"]).toBeTruthy();
    expect(r.out).toContain("pk_new");
  });

  test("keys revoke without --yes and no terminal exits 2 and never calls the API", async () => {
    // No org either, so even the /me lookup must not happen.
    const r = await sb(["keys", "revoke", "prj_1", "key_1"], {
      env: { SHOWBUG_ORG: "" },
    });
    expect(r.code).toBe(2);
    expect(r.err).toContain("pass --yes");
    expect(r.err).toContain("(usage)");
    expect(fake.seen).toHaveLength(0);
  });

  test("keys revoke --yes deletes the key", async () => {
    const r = await sb(["keys", "revoke", "prj_1", "key_1", "--yes"]);
    expect(r.code).toBe(0);
    expect(line(fake.seen[0])).toBe(
      "DELETE /orgs/org_1/projects/prj_1/keys/key_1",
    );
    expect(r.out).toContain("revoked");
  });

  test("on a terminal, revoke asks first and only a yes goes through", async () => {
    const args = ["keys", "revoke", "prj_1", "key_1"];
    const no = await sb(args, { tty: true, answers: ["n"] });
    expect(no.code).toBe(1);
    expect(no.err).toContain("(aborted)");
    expect(no.asked[0].prompt).toContain("prj_1 key_1");
    expect(fake.seen).toHaveLength(0);
    const yes = await sb(args, { tty: true, answers: ["y"] });
    expect(yes.code).toBe(0);
    expect(fake.seen.map(line)).toEqual([
      "DELETE /orgs/org_1/projects/prj_1/keys/key_1",
    ]);
  });

  test("origins add, list and remove", async () => {
    const add = await sb(["origins", "add", "prj_1", "https://new.test"]);
    expect(fake.seen[0].body).toEqual({ origin: "https://new.test" });
    expect(add.out).toBe("https://demo.test\nhttps://new.test\n");

    fake.seen.length = 0;
    const refused = await sb([
      "origins",
      "remove",
      "prj_1",
      "https://new.test",
    ]);
    expect([refused.code, fake.seen.length]).toEqual([2, 0]);

    const rm = await sb([
      "origins",
      "remove",
      "prj_1",
      "https://new.test",
      "--yes",
    ]);
    expect(fake.seen[0].query).toEqual({ origin: "https://new.test" });
    expect(line(fake.seen[0])).toBe(
      "DELETE /orgs/org_1/projects/prj_1/origins",
    );
    expect(rm.out).toBe("https://demo.test\n");
    expect((await sb(["origins", "list", "prj_1"])).out).toBe(
      "https://demo.test\n",
    );
  });

  test("a 204 answers {ok:true}", async () => {
    const json = await sb(["members", "remove", "usr_2", "--yes", "--json"]);
    expect(json.out).toBe('{"ok":true}\n');
    expect((await sb(["members", "remove", "usr_2", "--yes"])).out).toBe(
      "ok: true\n",
    );
  });
});

describe("pagination", () => {
  test("--all follows nextCursor across 3 pages into one merged object", async () => {
    const r = await sb(["sessions", "list", "--all", "--limit", "2", "--json"]);
    const body = JSON.parse(r.out);
    expect(body.sessions.map((s: { id: string }) => s.id)).toEqual([
      "ses_1",
      "ses_2",
      "ses_3",
      "ses_4",
      "ses_5",
    ]);
    expect(Object.keys(body)).toEqual(["sessions", "nextCursor"]);
    expect(body.nextCursor).toBeNull();
    expect(fake.seen.map((s) => s.query)).toEqual([
      { limit: "2" },
      { limit: "2", cursor: "c2" },
      { limit: "2", cursor: "c4" },
    ]);
  });

  test("without --all one page is shown, with the cursor to continue from", async () => {
    const r = await sb(["sessions", "list", "--limit", "2"]);
    expect(fake.seen).toHaveLength(1);
    expect(r.out).toContain("ses_2");
    expect(r.out).not.toContain("ses_3");
    expect(r.out).toContain("more: --cursor c2 (or --all)");
    const next = await sb([
      "sessions",
      "list",
      "--limit",
      "2",
      "--cursor",
      "c2",
    ]);
    expect(next.out).toContain("ses_3");
  });

  test("filters become query parameters", async () => {
    await sb(["sessions", "list", "--project", "prj_1", "--status", "ended"]);
    expect(fake.seen[0].query).toEqual({ project: "prj_1", status: "ended" });
  });
});

describe("errors and exit codes", () => {
  test("an API error prints `error: message (code)` and exits 1", async () => {
    const r = await sb(["projects", "get", "prj_missing"]);
    expect([r.code, r.out, r.err]).toEqual([
      1,
      "",
      "error: Project not found. (not_found)\n",
    ]);
  });

  test("--json errors go to stderr as {error:{code,message,status}}", async () => {
    const r = await sb(["projects", "get", "prj_missing", "--json"]);
    expect(r.code).toBe(1);
    expect(r.out).toBe("");
    expect(JSON.parse(r.err)).toEqual({
      error: { code: "not_found", message: "Project not found.", status: 404 },
    });
  });

  test("401 and 403 are auth errors (exit 3)", async () => {
    const bad = await sb(["projects", "list"], {
      env: { SHOWBUG_TOKEN: OTHER_TOKEN },
    });
    expect([bad.code, bad.err.includes("(unauthenticated)")]).toEqual([
      3,
      true,
    ]);
    const other = await sb([
      "projects",
      "list",
      "--org",
      "org_other",
      "--json",
    ]);
    expect(other.code).toBe(3);
    expect(JSON.parse(other.err).error).toMatchObject({
      code: "forbidden",
      status: 403,
    });
  });

  test("an unreachable API exits 4 after retrying", async () => {
    const gone = fakeApi();
    const url = gone.url;
    gone.stop();
    const r = await sb(["projects", "list"], { env: { SHOWBUG_API_URL: url } });
    expect(r.code).toBe(4);
    expect(r.err).toContain("(network_error)");
    expect(r.err).toContain(url);
    expect(r.sleeps).toEqual([500, 1000, 2000]);
    const j = await sb(["projects", "list", "--json"], {
      env: { SHOWBUG_API_URL: url },
    });
    expect(JSON.parse(j.err).error).toMatchObject({
      code: "network_error",
      status: null,
    });
  });

  test("usage mistakes exit 2 before any request", async () => {
    const bad = [
      ["frobnicate"],
      ["projects", "frobnicate"],
      ["projects"],
      ["projects", "list", "--bogus"],
      ["projects", "list", "--limit", "3"],
      ["keys", "revoke", "prj_1"],
      ["projects", "get", "a", "b"],
      ["integrations", "add-webhook", "prj_1"],
      ["api", "FETCH", "/me"],
      ["api", "GET", "me"],
      ["projects", "list", "--org"],
    ];
    for (const args of bad) {
      const r = await sb(args, { env: { SHOWBUG_ORG: "" } });
      expect([args.join(" "), r.code]).toEqual([args.join(" "), 2]);
      expect(r.err).toMatch(/^error: .+ \(usage\)\n$/);
    }
    expect(fake.seen).toHaveLength(0);
    const j = await sb(["frobnicate", "--json"]);
    expect(JSON.parse(j.err)).toEqual({
      error: { code: "usage", message: expect.any(String), status: null },
    });
  });

  test("a malformed token from the environment is a usage error without a request", async () => {
    const r = await sb(["projects", "list"], {
      env: { SHOWBUG_TOKEN: "sbp_nope" },
    });
    expect([r.code, fake.seen.length]).toEqual([2, 0]);
  });
});

describe("the token is never printed", () => {
  test("a token echoed by the server is masked to sbp_… and the last 4 characters", async () => {
    fake.faults.push({
      match: "GET /api/v1/orgs/org_1/projects/prj_1",
      status: 500,
      message: `boom ${TOKEN}`,
    });
    const r = await sb(["projects", "get", "prj_1"]);
    expect(r.err).toContain(`boom sbp_…${TOKEN.slice(-4)}`);
    // A token typed where a command belongs is echoed in the usage error: masked too.
    const typo = await sb([TOKEN, "--json"]);
    expect(JSON.parse(typo.err).error.message).toContain(
      `'sbp_…${TOKEN.slice(-4)}'`,
    );
  });
});

describe("configuration", () => {
  test("defaults, and flags > env > config file", () => {
    expect(settings({}, {}, {}).apiUrl).toBe(DEFAULT_API_URL);
    expect(DEFAULT_API_URL).toBe("https://api.showbugai.com");
    expect(settings({ SHOWBUG_API_URL: "http://x.test/" }, {}, {}).apiUrl).toBe(
      "http://x.test",
    );
    const file = { apiUrl: "http://file.test", token: "file", org: "o_file" };
    const env = {
      SHOWBUG_API_URL: "http://env.test",
      SHOWBUG_TOKEN: "env",
      SHOWBUG_ORG: "o_env",
    };
    expect(settings({}, {}, file)).toEqual({
      apiUrl: "http://file.test",
      token: "file",
      org: "o_file",
    });
    expect(settings(env, {}, file)).toEqual({
      apiUrl: "http://env.test",
      token: "env",
      org: "o_env",
    });
    expect(
      settings(
        env,
        { apiUrl: "http://flag.test", token: "flag", org: "o_flag" },
        file,
      ),
    ).toEqual({
      apiUrl: "http://flag.test",
      token: "flag",
      org: "o_flag",
    });
  });

  test("an API URL that is not http(s) is a usage error", async () => {
    for (const url of ["localhost:8001", "not a url", "ftp://x.test"]) {
      const r = await sb(["whoami", "--api-url", url]);
      expect([url, r.code]).toEqual([url, 2]);
    }
    expect(fake.seen).toHaveLength(0);
  });

  test("the API URL comes from the flag, then env, then the config file", async () => {
    saveFile({ apiUrl: "http://127.0.0.1:1", token: TOKEN, org: "org_1" });
    const none = { SHOWBUG_API_URL: "", SHOWBUG_TOKEN: "", SHOWBUG_ORG: "" };
    expect((await sb(["whoami"], { env: none })).code).toBe(4); // the file's URL is dead
    expect(
      (await sb(["whoami"], { env: { ...none, SHOWBUG_API_URL: fake.url } }))
        .code,
    ).toBe(0);
    const flag = await sb(["whoami", "--api-url", `${fake.url}/`], {
      env: { ...none, SHOWBUG_API_URL: "http://127.0.0.1:1" },
    });
    expect(flag.code).toBe(0);
  });

  test("the org defaults to the token's only org, looked up once and cached", async () => {
    saveFile({ apiUrl: fake.url, token: TOKEN });
    const env = { SHOWBUG_TOKEN: "", SHOWBUG_API_URL: "", SHOWBUG_ORG: "" };
    expect((await sb(["projects", "list"], { env })).code).toBe(0);
    expect(fake.seen.map(line)).toEqual([
      "GET /me",
      "GET /orgs/org_1/projects",
    ]);
    expect(JSON.parse(readFileSync(CONFIG(), "utf8")).org).toBe("org_1");
    fake.seen.length = 0;
    await sb(["projects", "list"], { env });
    expect(fake.seen.map(line)).toEqual(["GET /orgs/org_1/projects"]);
  });

  test("an org cached for the saved token is not used with another token", async () => {
    saveFile({ apiUrl: fake.url, token: OTHER_TOKEN, org: "org_stale" });
    await sb(["projects", "list"], {
      env: { SHOWBUG_API_URL: "", SHOWBUG_ORG: "" },
    });
    expect(fake.seen.map(line)).toEqual([
      "GET /me",
      "GET /orgs/org_1/projects",
    ]);
    expect(JSON.parse(readFileSync(CONFIG(), "utf8")).org).toBe("org_stale");
  });

  test("global flags work before the command words too", async () => {
    const r = await sb(["--org", "org_1", "--json", "projects", "list"], {
      env: { SHOWBUG_ORG: "" },
    });
    expect(r.code).toBe(0);
    expect(line(fake.seen[0])).toBe("GET /orgs/org_1/projects");
    expect(JSON.parse(r.out).projects).toHaveLength(1);
  });

  test("--org beats SHOWBUG_ORG", async () => {
    await sb(["projects", "list", "--org", "org_1"], {
      env: { SHOWBUG_ORG: "org_env" },
    });
    expect(line(fake.seen[0])).toBe("GET /orgs/org_1/projects");
  });

  test("connect-github's --github-token is the GitHub token and the global --token stays the Showbug credential", async () => {
    fake.echo = true;
    const r = await sb(
      [
        "connections",
        "connect-github",
        "--token",
        TOKEN,
        "--github-token",
        "ghp_secret",
      ],
      { env: { SHOWBUG_TOKEN: OTHER_TOKEN } }, // the flag wins over the environment
    );
    expect(r.code).toBe(0);
    expect(fake.seen[0].headers.authorization).toBe(`Bearer ${TOKEN}`);
    expect(fake.seen[0].body).toEqual({ token: "ghp_secret" });
    expect(r.out + r.err).not.toContain("ghp_secret");
  });
});

describe("integrations through connections", () => {
  test("Linear: connect the organisation once, then send a project's reports through it", async () => {
    const con = await sb([
      "connections",
      "connect-linear",
      "--api-key",
      "lin_x",
      "--json",
    ]);
    expect(con.code).toBe(0);
    const { id } = JSON.parse(con.out);
    const dst = await sb([
      "integrations",
      "add-linear",
      "prj_1",
      "--connection",
      id,
      "--team-id",
      "t1",
      "--json",
    ]);
    expect(dst.err).toBe("");
    expect(dst.code).toBe(0);
    expect(JSON.parse(dst.out)).toMatchObject({
      kind: "linear",
      status: "active",
      connection: { id },
    });
    expect(fake.seen.map(line)).toEqual([
      "POST /orgs/org_1/connections/linear/api-key",
      "POST /orgs/org_1/projects/prj_1/integrations",
    ]);
    expect(fake.seen[1].body).toEqual({
      kind: "linear",
      connectionId: id,
      teamId: "t1",
    });
  });

  test("GitHub: without a repository the integration waits in setup; the connection is listed", async () => {
    const con = await sb([
      "connections",
      "connect-github",
      "--github-token",
      "ghp_x",
      "--json",
    ]);
    const { id } = JSON.parse(con.out);
    const dst = await sb([
      "integrations",
      "add-github",
      "prj_1",
      "--connection",
      id,
      "--json",
    ]);
    expect(dst.code).toBe(0);
    expect(JSON.parse(dst.out)).toMatchObject({
      kind: "github",
      status: "setup",
    });
    const listed = await sb(["connections", "list"]);
    expect(listed.out).toContain(id);
    expect(listed.out).toContain("github");
  });

  test("add-linear needs a connection, not a provider key", async () => {
    const r = await sb([
      "integrations",
      "add-linear",
      "prj_1",
      "--api-key",
      "lin_x",
    ]);
    expect(r.code).toBe(2);
    expect(fake.seen).toHaveLength(0);
  });
});

describe("help and version", () => {
  test("--help at every level is generated from the command table", async () => {
    const top = await sb(["--help"]);
    expect(top.code).toBe(0);
    for (const c of commands) expect(top.out).toContain(c.words.join(" "));
    expect(top.out).toContain("Exit codes:");
    expect(top.out).toContain("--idempotency-key");
    expect((await sb(["projects", "--help"])).out).toContain(
      "projects update <project>",
    );
    const one = await sb(["projects", "update", "--help"]);
    expect(one.out).toContain(
      "Usage: showbug projects update <project> [flags]",
    );
    expect(one.out).toContain("--review-required");
    expect((await sb(["keys", "revoke", "-h"])).out).toContain("Destructive");
    expect((await sb(["sessions", "list", "--help"])).out).toContain("--all");
    expect(fake.seen).toHaveLength(0);
  });

  test("bare showbug prints the help; --version and -v print the version", async () => {
    expect((await sb([])).out).toContain("Usage: showbug");
    expect((await sb(["--version"])).out).toBe(`${pkg.version}\n`);
    expect((await sb(["-v"])).out).toBe(`${pkg.version}\n`);
  });
});

// Every command maps 1:1 to the contract in .audit/agentplatform-status.md.
describe("command table against the contract", () => {
  const P = "/orgs/org_1/projects/prj_1";
  const I = `${P}/integrations`;
  const C = "/orgs/org_1/connections";
  type Row = { args: string[]; req: string; query?: object; body?: object };
  const MAP: Row[] = [
    { args: ["whoami"], req: "GET /me" },
    { args: ["projects", "list"], req: "GET /orgs/org_1/projects" },
    { args: ["projects", "get", "prj_1"], req: `GET ${P}` },
    {
      args: ["projects", "create", "Shop", "--origin", "https://a.test"],
      req: "POST /orgs/org_1/projects",
      body: { name: "Shop", allowedOrigins: ["https://a.test"] },
    },
    {
      args: ["projects", "update", "prj_1", "--status", "suspended"],
      req: `PATCH ${P}`,
      body: { status: "suspended" },
    },
    { args: ["keys", "list", "prj_1"], req: `GET ${P}/keys` },
    {
      args: ["keys", "create", "prj_1", "--label", "web"],
      req: `POST ${P}/keys`,
      body: { label: "web" },
    },
    {
      args: ["keys", "revoke", "prj_1", "key_1", "--yes"],
      req: `DELETE ${P}/keys/key_1`,
    },
    { args: ["origins", "list", "prj_1"], req: `GET ${P}/origins` },
    {
      args: ["origins", "add", "prj_1", "https://x.test"],
      req: `POST ${P}/origins`,
      body: { origin: "https://x.test" },
    },
    {
      args: ["origins", "remove", "prj_1", "https://x.test", "--yes"],
      req: `DELETE ${P}/origins`,
      query: { origin: "https://x.test" },
    },
    { args: ["integrations", "list", "prj_1"], req: `GET ${I}` },
    {
      args: [
        "integrations",
        "add-webhook",
        "prj_1",
        "--url",
        "https://hook.test",
        "--events",
        "session.completed,ticket.created",
      ],
      req: `POST ${I}/webhook`,
      body: {
        url: "https://hook.test",
        events: ["session.completed", "ticket.created"],
      },
    },
    {
      args: [
        "integrations",
        "add-linear",
        "prj_1",
        "--connection",
        "con_1",
        "--team-id",
        "t1",
        "--team-name",
        "Web",
        "--label-ids",
        "l1,l2",
        "--linear-project-id",
        "lp1",
      ],
      req: `POST ${I}`,
      body: {
        kind: "linear",
        connectionId: "con_1",
        teamId: "t1",
        teamName: "Web",
        labelIds: ["l1", "l2"],
        linearProjectId: "lp1",
      },
    },
    {
      args: [
        "integrations",
        "add-github",
        "prj_1",
        "--connection",
        "con_2",
        "--repo",
        "acme/app",
        "--labels",
        "bug",
      ],
      req: `POST ${I}`,
      body: {
        kind: "github",
        connectionId: "con_2",
        repo: "acme/app",
        labels: ["bug"],
      },
    },
    { args: ["connections", "list"], req: `GET ${C}` },
    {
      args: ["connections", "connect-linear", "--api-key", "lin_x"],
      req: `POST ${C}/linear/api-key`,
      body: { apiKey: "lin_x" },
    },
    {
      args: ["connections", "connect-github", "--github-token", "ghp_x"],
      req: `POST ${C}/github/pat`,
      body: { token: "ghp_x" },
    },
    {
      args: ["connections", "options", "con_1", "--team", "t1"],
      req: `GET ${C}/con_1/options`,
      query: { team: "t1" },
    },
    {
      args: ["connections", "test", "con_1"],
      req: `POST ${C}/con_1/test`,
    },
    {
      args: ["connections", "remove", "con_1", "--yes"],
      req: `DELETE ${C}/con_1`,
    },
    {
      args: [
        "integrations",
        "update",
        "prj_1",
        "dst_1",
        "--paused",
        "true",
        "--events",
        "ticket.created",
      ],
      req: `PATCH ${I}/dst_1`,
      body: { status: "paused", events: ["ticket.created"] },
    },
    {
      args: [
        "integrations",
        "update",
        "prj_1",
        "dst_1",
        "--paused",
        "false",
        "--repo",
        "acme/app",
        "--team-id",
        "t1",
      ],
      req: `PATCH ${I}/dst_1`,
      body: { status: "active", repo: "acme/app", teamId: "t1" },
    },
    {
      args: ["integrations", "test", "prj_1", "dst_1"],
      req: `POST ${I}/dst_1/test`,
    },
    {
      args: ["integrations", "rotate-secret", "prj_1", "dst_1", "--yes"],
      req: `POST ${I}/dst_1/rotate-secret`,
    },
    {
      args: ["integrations", "remove", "prj_1", "dst_1", "--yes"],
      req: `DELETE ${I}/dst_1`,
    },
    {
      args: [
        "deliveries",
        "list",
        "prj_1",
        "--status",
        "dead",
        "--destination",
        "dst_1",
        "--session",
        "ses_1",
        "--limit",
        "5",
      ],
      req: `GET ${I}/deliveries`,
      query: {
        status: "dead",
        destination: "dst_1",
        session: "ses_1",
        limit: "5",
      },
    },
    {
      args: ["deliveries", "retry", "prj_1", "del_1"],
      req: `POST ${I}/deliveries/del_1/retry`,
    },
    { args: ["sessions", "list"], req: "GET /orgs/org_1/sessions" },
    {
      args: ["sessions", "get", "ses_1"],
      req: "GET /orgs/org_1/sessions/ses_1",
    },
    {
      args: ["sessions", "retry-tickets", "ses_1"],
      req: "POST /orgs/org_1/sessions/ses_1/ticket/retry",
    },
    { args: ["members", "list"], req: "GET /orgs/org_1/members" },
    {
      args: ["members", "role", "usr_2", "admin"],
      req: "PATCH /orgs/org_1/members/usr_2",
      body: { role: "admin" },
    },
    {
      args: ["members", "remove", "usr_2", "--yes"],
      req: "DELETE /orgs/org_1/members/usr_2",
    },
    { args: ["invites", "list"], req: "GET /orgs/org_1/invites" },
    {
      args: ["invites", "create", "a@b.test", "--role", "member"],
      req: "POST /orgs/org_1/invites",
      body: { email: "a@b.test", role: "member" },
    },
    {
      args: ["invites", "resend", "inv_1"],
      req: "POST /orgs/org_1/invites/inv_1/resend",
    },
    {
      args: ["invites", "revoke", "inv_1", "--yes"],
      req: "DELETE /orgs/org_1/invites/inv_1",
    },
    {
      args: ["audit", "--limit", "10"],
      req: "GET /orgs/org_1/audit",
      query: { limit: "10" },
    },
    {
      args: ["usage", "--period", "2026-11"],
      req: "GET /orgs/org_1/usage",
      query: { period: "2026-11" },
    },
    { args: ["org", "get"], req: "GET /orgs/org_1" },
    {
      args: ["org", "rename", "New Name"],
      req: "PATCH /orgs/org_1",
      body: { name: "New Name" },
    },
    {
      args: ["api", "GET", "/orgs/{org}/projects?limit=5"],
      req: "GET /orgs/org_1/projects",
      query: { limit: "5" },
    },
    {
      args: ["api", "PUT", "/api/v1/orgs/org_1/x", "--data", '{"a":1}'],
      req: "PUT /orgs/org_1/x",
      body: { a: 1 },
    },
    {
      args: ["api", "delete", "/orgs/org_1/x", "--yes"],
      req: "DELETE /orgs/org_1/x",
    },
  ];
  const CREATES = [
    "projects create",
    "keys create",
    "invites create",
    "invites resend",
    "integrations add-webhook",
    "integrations add-linear",
    "integrations add-github",
    "connections connect-linear",
    "connections connect-github",
  ];
  const nameOf = (args: string[]) =>
    commands
      .find((c) => c.words.every((w, i) => args[i] === w))!
      .words.join(" ");

  test("every command is covered here", () => {
    const names = commands
      .map((c) => c.words.join(" "))
      // these run several calls of their own and have their own test files
      .filter((n) => !["login", "logout", "init", "doctor", "snippet"].includes(n));
    expect([...new Set(MAP.map((m) => nameOf(m.args)))].sort()).toEqual(
      names.sort(),
    );
  });

  for (const m of MAP)
    test(m.args.join(" "), async () => {
      fake.echo = true;
      const r = await sb(m.args);
      expect(r.err).toBe("");
      expect(r.code).toBe(0);
      expect(fake.seen).toHaveLength(1);
      const [call] = fake.seen;
      expect(line(call)).toBe(m.req);
      expect(call.query).toEqual(m.query ?? {});
      expect(call.body).toEqual(m.body);
      // Only the creates send an Idempotency-Key on their own.
      expect(!!call.headers["idempotency-key"]).toBe(
        CREATES.includes(nameOf(m.args)),
      );
    });
});

// The real entry point, as a process: stdin, exit codes, the saved config, and the shebang'd bundle.
describe("process", () => {
  // `bun run build && SHOWBUG_TEST_NODE=1 bun test` runs this block against dist/cli.js under Node.
  const root = join(import.meta.dir, "..");
  const entry =
    process.env.SHOWBUG_TEST_NODE === "1"
      ? ["node", join(root, "dist/cli.js")]
      : [process.execPath, join(root, "src/cli.ts")];

  async function proc(
    args: string[],
    stdin = "",
    env: Record<string, string> = {},
  ) {
    const p = Bun.spawn([...entry, ...args], {
      env: {
        PATH: process.env.PATH ?? "",
        HOME: home,
        XDG_CONFIG_HOME: home,
        SHOWBUG_API_URL: fake.url,
        ...env,
      },
      stdin: "pipe",
      stdout: "pipe",
      stderr: "pipe",
    });
    p.stdin.write(stdin);
    p.stdin.end();
    const [out, err, code] = await Promise.all([
      new Response(p.stdout).text(),
      new Response(p.stderr).text(),
      p.exited,
    ]);
    expect(out + err).not.toContain(TOKEN);
    return { out, err, code };
  }

  test("--version and usage errors", async () => {
    expect(await proc(["--version"])).toEqual({
      out: `${pkg.version}\n`,
      err: "",
      code: 0,
    });
    const bad = await proc(["nope"]);
    expect(bad.code).toBe(2);
    expect(bad.err).toBe(
      "error: unknown command 'nope'; run 'showbug --help' (usage)\n",
    );
  });

  test("login from stdin, then commands use the saved config", async () => {
    const login = await proc(["login"], `${TOKEN}\n`);
    expect(login.code).toBe(0);
    expect(login.out).toContain("Acme (org_1)");
    expect(statSync(CONFIG()).mode & 0o777).toBe(0o600);
    const list = await proc(["projects", "list"]);
    expect([list.code, list.out]).toEqual([
      0,
      "ID     NAME  STATUS  ORIGINS\nprj_1  Demo  active  https://demo.test\n",
    ]);
    const missing = await proc(["projects", "get", "nope", "--json"]);
    expect(missing.code).toBe(1);
    expect(JSON.parse(missing.err).error.status).toBe(404);
    const refused = await proc(["whoami"], "", { SHOWBUG_TOKEN: OTHER_TOKEN });
    expect(refused.code).toBe(3);
  });

  test("destructive without --yes and no terminal exits 2", async () => {
    for (const args of [
      ["keys", "revoke", "prj_1", "key_1"],
      ["integrations", "rotate-secret", "prj_1", "dst_1"],
    ]) {
      const r = await proc(args, "", {
        SHOWBUG_TOKEN: TOKEN,
        SHOWBUG_ORG: "org_1",
      });
      expect(r.code).toBe(2);
    }
    expect(fake.seen).toHaveLength(0);
  });
});
