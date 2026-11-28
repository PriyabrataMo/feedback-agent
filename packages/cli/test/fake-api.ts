// A fake Showbug API for the tests: records every request, keeps a tiny in-memory state.
export const TOKEN = `sbp_${"abcdefghij".repeat(5).slice(0, 43)}`;
export const OTHER_TOKEN = `sbp_${"0123456789".repeat(5).slice(0, 43)}`;

export const ME = {
  user: { id: "usr_1", email: "jane@acme.com", name: "Jane Doe" },
  orgs: [
    {
      id: "org_1",
      name: "Acme",
      slug: "acme",
      status: "active",
      role: "admin",
    },
  ],
  token: {
    id: "tok_1",
    name: "ci-bot",
    scopes: ["projects:read", "projects:write"],
    expiresAt: "2027-01-01T00:00:00Z",
  },
  apiUrl: "https://api.example.test",
  loaderUrl: "https://app.example.test/sdk/loader.js",
  dashboardUrl: "https://app.example.test",
  docsUrl: "https://app.example.test/docs",
};

export type Seen = {
  method: string;
  path: string;
  query: Record<string, string>;
  headers: Record<string, string>;
  body: unknown;
};
/** The first request matching "METHOD /path" is handled, then answered with this instead (a lost response). */
export type Fault = {
  match: string;
  status: number;
  headers?: Record<string, string>;
  message?: string;
};
type Row = Record<string, unknown>;

/** What each poll of POST /device/token answers, in turn (the last one repeats). */
export type DeviceStep = "pending" | "slow_down" | "denied" | "expired" | "ok";

/** What the API grants a sign-in that asks for no scopes: every :read scope it has. */
export const DEFAULT_SCOPES = ["org:read", "projects:read", "sessions:read"];

const SESSIONS = [1, 2, 3, 4, 5].map((n) => ({
  id: `ses_${n}`,
  projectId: "prj_1",
  status: "ended",
  title: `Checkout fails ${n}`,
  severity: n === 1 ? "high" : "low",
  ticketStatus: "created",
  ticketUrl: `https://linear.test/ENG-${n}`,
  startedAt: `2026-11-0${n}T10:00:00Z`,
  endedAt: `2026-11-0${n}T10:01:00Z`,
  url: `https://demo.test/page/${n}`,
  // What the list view leaves out:
  transcript: [{ role: "user", text: `it broke ${n}` }],
  context: { consoleErrors: [] },
  summary: `Summary ${n}`,
}));
const SUMMARY = [
  "id",
  "projectId",
  "status",
  "title",
  "severity",
  "url",
  "startedAt",
  "endedAt",
  "ticketStatus",
  "ticketUrl",
];

const json = (
  data: unknown,
  status = 200,
  headers: Record<string, string> = {},
) => Response.json(data, { status, headers });
const fail = (
  status: number,
  code: string,
  message: string,
  headers = {},
  more: Row = {},
) => json({ error: { code, message, ...more } }, status, headers);

const keyOf = (n: number | string) => ({
  id: `key_${n}`,
  publicKey: `pk_new_key_${n}`,
  label: null,
  status: "active",
});

export function fakeApi() {
  const seen: Seen[] = [];
  const faults: Fault[] = [];
  const projects = new Map<string, Row>();
  const replays = new Map<string, Row>();
  const bucketSeen: { path: string; headers: Record<string, string> }[] = [];

  /** The place a recording is redirected to: another origin, which must never see the API's token. */
  const bucket = Bun.serve({
    port: 0,
    fetch(req) {
      const url = new URL(req.url);
      bucketSeen.push({
        path: url.pathname,
        headers: Object.fromEntries(req.headers),
      });
      return new Response(
        url.pathname.endsWith("events") ? '[{"from":"bucket"}]' : "BUCKET-VIDEO",
        {
          headers: {
            "content-type": url.pathname.endsWith("events")
              ? "application/json"
              : "video/mp4",
          },
        },
      );
    },
  });

  const api = {
    url: "",
    bucketUrl: `http://127.0.0.1:${bucket.port}`,
    bucketSeen,
    seen,
    faults,
    projects,
    /** Answer every authenticated request with {}: for tests that only look at what was sent. */
    echo: false,
    /** What GET /me answers. */
    me: ME as Row,
    /** Fields that replace the install answer's (an API that sends something odd). */
    install: {} as Row,
    /** The first n GETs of the sessions list answer an empty list (a first report that is yet to come). */
    emptyPolls: 0,
    /** Send media and events to the bucket (a 307), as the API does when direct playback is on. */
    redirect: false,
    device: {
      script: ["pending", "ok"] as DeviceStep[],
      polls: 0,
      interval: 5,
      expiresIn: 600,
      requests: [] as unknown[],
      /** What the API calls the page to open (a hostile one is not opened). */
      complete: "https://app.example.test/device?code=ABCD-EFGH",
      /** Leave the deviceCode out of the answer: an API that is not this one. */
      broken: false,
    },
    reset() {
      seen.length = 0;
      faults.length = 0;
      replays.clear();
      bucketSeen.length = 0;
      api.echo = false;
      api.me = ME;
      api.install = {};
      api.emptyPolls = 0;
      api.redirect = false;
      Object.assign(api.device, {
        script: ["pending", "ok"],
        polls: 0,
        interval: 5,
        expiresIn: 600,
        requests: [],
        complete: "https://app.example.test/device?code=ABCD-EFGH",
        broken: false,
      });
      projects.clear();
      projects.set("prj_1", {
        id: "prj_1",
        name: "Demo",
        slug: "demo",
        status: "active",
        allowedOrigins: ["https://demo.test"],
        reviewRequired: false,
        keys: [
          {
            id: "key_1",
            publicKey: "pk_demo_key_1",
            label: "Default",
            status: "active",
          },
        ],
      });
    },
    stop: () => {
      server.stop(true);
      bucket.stop(true);
    },
  };

  /** The sign-in endpoints: no credential yet, so they are answered before the token is checked. */
  function device(c: Seen): Response {
    const d = api.device;
    if (c.path.endsWith("/device/code")) {
      d.requests.push(c.body);
      const b = (c.body ?? {}) as Row;
      if (d.broken) return json({ hello: "not the device endpoint" });
      if (((b.scopes as string[]) ?? []).some((x) => x.startsWith("nope")))
        return fail(
          422,
          "invalid_scopes",
          "Scopes must be a non-empty list of known scope names.",
          {},
          { field: "scopes", allowed: ["org:read", "projects:read"] },
        );
      return json({
        deviceCode: "dvc_".padEnd(47, "x"),
        userCode: "ABCD-EFGH",
        verificationUri: "https://app.example.test/device",
        verificationUriComplete: d.complete,
        expiresIn: d.expiresIn,
        interval: d.interval,
        scopes: b.scopes ?? DEFAULT_SCOPES,
        clientName: b.clientName ?? null,
      });
    }
    d.requests.push(c.body);
    const step = d.script[Math.min(d.polls++, d.script.length - 1)];
    switch (step) {
      case "ok":
        return json({
          token: TOKEN,
          tokenType: "Bearer",
          orgId: "org_1",
          scopes: ["projects:read"],
          expiresAt: "2027-01-01T00:00:00Z",
          name: "showbug CLI",
        });
      case "slow_down":
        return fail(400, "slow_down", "Wait longer between polls.", {
          "retry-after": "5",
        });
      case "denied":
        return fail(400, "access_denied", "The request was denied.");
      case "expired":
        return fail(400, "expired_token", "The code expired.");
      default:
        return fail(400, "authorization_pending", "Waiting for approval.");
    }
  }

  const installOf = (project: Row) => {
    const key = (project.keys as Row[]).find((k) => k.status === "active");
    if (!key)
      return fail(409, "no_active_key", "This project has no active key.");
    const loader = ME.loaderUrl;
    const api_ = ME.apiUrl;
    const html = `<script\n  src="${loader}"\n  data-key="${key.publicKey}"\n  data-api="${api_}"\n  async\n></script>`;
    return json({
      projectId: project.id,
      projectName: project.name,
      framework: "html",
      snippet: html,
      html,
      nextjs: "// app/layout.tsx ...",
      react: "// showbug.tsx ...",
      loaderUrl: loader,
      apiUrl: api_,
      publicKey: key.publicKey,
      keyId: key.id,
      allowedOrigins: project.allowedOrigins,
      docsUrl: ME.docsUrl,
      ...api.install,
    });
  };

  function route(c: Seen): Response {
    const path = c.path.replace(/^\/api\/v1/, "");
    const body = (c.body ?? {}) as Row;
    if (api.echo) return json({});
    if (path === "/me") return json(api.me);
    if (path.startsWith("/orgs/") && !path.startsWith("/orgs/org_1"))
      return fail(
        403,
        "forbidden",
        "You are not a member of this organisation.",
      );
    if (path === "/orgs/org_1/projects" && c.method === "GET")
      return json({ projects: [...projects.values()] });
    if (path === "/orgs/org_1/projects" && c.method === "POST") {
      const key = c.headers["idempotency-key"];
      if (key && replays.has(key))
        return json(replays.get(key), 201, { "idempotent-replayed": "true" });
      const n = projects.size + 1;
      const project = {
        id: `prj_${n}`,
        name: body.name,
        slug: String(body.name).toLowerCase().replace(/[^a-z0-9]+/g, "-"),
        status: "active",
        allowedOrigins: body.allowedOrigins ?? [],
        keys: [keyOf(n)],
      };
      projects.set(project.id, project);
      if (key) replays.set(key, project);
      return json(project, 201);
    }
    if (path === "/orgs/org_1/sessions") {
      if (api.emptyPolls > 0) {
        api.emptyPolls--;
        return json({ sessions: [], nextCursor: null });
      }
      const start = c.query.cursor ? Number(c.query.cursor.slice(1)) : 0;
      const end = start + Number(c.query.limit ?? 200);
      const from = c.query.from ? Date.parse(c.query.from) : 0;
      let rows = SESSIONS.filter((s) => Date.parse(s.startedAt) >= from);
      if (c.query.q) rows = rows.filter((s) => s.url.includes(c.query.q));
      if (c.query.order === "asc") rows = [...rows].reverse();
      const keep = c.query.fields
        ? c.query.fields.split(",")
        : c.query.view === "summary"
          ? SUMMARY
          : undefined;
      const page = rows
        .slice(start, end)
        .map((s) =>
          keep
            ? Object.fromEntries(Object.entries(s).filter(([k]) => keep.includes(k)))
            : s,
        );
      return json({
        sessions: page,
        nextCursor: end < rows.length ? `c${end}` : null,
      });
    }
    const media = path.match(/^\/orgs\/org_1\/sessions\/(\w+)\/(media|events)$/);
    if (media) {
      if (media[1] === "ses_gone")
        return fail(404, "not_found", "Not found, or you do not have access to it.");
      if (c.query.redirect === "true" && api.redirect)
        return new Response(null, {
          status: 307,
          headers: { location: `${api.bucketUrl}/${media[2]}-${media[1]}?sig=s1` },
        });
      return media[2] === "events"
        ? json([{ type: 2 }])
        : new Response("API-VIDEO", { headers: { "content-type": "video/webm" } });
    }
    if (path === "/orgs/org_1/tokens")
      return json({
        tokens: [
          {
            id: "tok_1",
            name: "ci-bot",
            scopes: ["projects:read"],
            hint: "abcd",
            status: "active",
            createdAt: "2026-11-01T00:00:00Z",
            expiresAt: "2026-12-01T00:00:00Z",
            lastUsedAt: null,
            revokedAt: null,
            createdBy: "usr_1",
          },
        ],
        scopes: [],
      });
    if (path === "/orgs/org_1/connections")
      return json({
        connections: [
          {
            id: "con_1",
            kind: "linear",
            auth: "api_key",
            status: "active",
            account: { name: "Acme workspace" },
          },
        ],
        providers: {},
      });
    if (path === "/orgs/org_1/connections/con_1/options")
      return json({ teams: [{ id: "team_1", name: "Web" }], labels: [] });
    if (c.method === "DELETE" && path === "/orgs/org_1/members/usr_2")
      return new Response(null, { status: 204 });
    const m = path.match(/^\/orgs\/org_1\/projects\/(\w+)(\/.*)?$/);
    if (!m) return fail(404, "not_found", "No such endpoint.");
    const project = projects.get(m[1]);
    if (!project) return fail(404, "not_found", "Project not found.");
    const origins = project.allowedOrigins as string[];
    const keys = project.keys as Row[];
    if (project.id === "prj_ro" && c.method !== "GET")
      return fail(
        403,
        "insufficient_scope",
        "This API token does not have the `projects:write` scope this endpoint needs.",
        {},
        { requiredScope: "projects:write" },
      );
    switch (`${c.method} ${m[2] ?? ""}`) {
      case "GET ":
        return json(project);
      case "PATCH ":
        Object.assign(project, body);
        return json(project);
      case "GET /keys":
        return json({ keys });
      case "POST /keys": {
        const key = { ...keyOf(`${project.id}_${keys.length + 1}`), label: body.label ?? null };
        keys.push(key);
        return json(key, 201);
      }
      case "DELETE /keys/key_1":
        Object.assign(keys[0], { status: "revoked" });
        return json(keys[0]);
      case "GET /origins":
        return json({ origins });
      case "POST /origins":
        if (!origins.includes(String(body.origin)))
          origins.push(String(body.origin));
        return json({ origins });
      case "DELETE /origins":
        project.allowedOrigins = origins.filter((o) => o !== c.query.origin);
        return json({ origins: project.allowedOrigins });
      case "GET /install":
        return installOf(project);
      case "POST /verify": {
        const html = String(body.html ?? "");
        const tag = /data-key="(pk_[^"]+)"/.exec(html);
        const key = keys.find((k) => k.status === "active");
        const origin = new URL(String(body.url)).origin;
        const checks = [
          { check: "page", ok: true, fix: null, detail: "HTTP 200" },
          {
            check: "tag",
            ok: Boolean(tag),
            fix: tag ? null : "Add the snippet before </body>.",
            detail: null,
          },
          {
            check: "key",
            ok: tag?.[1] === key?.publicKey,
            fix: tag?.[1] === key?.publicKey ? null : "Use the project's key.",
            detail: tag?.[1] ?? null,
          },
          {
            check: "origin",
            ok: origins.includes(origin),
            fix: origins.includes(origin)
              ? null
              : `showbug origins add ${project.id} ${origin}`,
            detail: origin,
          },
        ];
        return json({
          ok: checks.every((k) => k.ok),
          url: body.url,
          origin,
          checks,
        });
      }
      case "GET /integrations":
        return json({
          destinations: [
            {
              id: "dst_lin",
              kind: "linear",
              status: "active",
              account: { name: "Acme workspace" },
              connection: { id: "con_1", kind: "linear" },
              config: { team_name: "Web" },
            },
            {
              id: "dst_hook",
              kind: "webhook",
              status: "active",
              account: {},
              connection: null,
              config: { url: "https://hook.test" },
            },
          ],
          providers: {},
        });
      case "POST /integrations/webhook": {
        const key = c.headers["idempotency-key"];
        const destination = { id: "dst_hook", kind: "webhook", status: "active" };
        const answer = replays.has(`w:${key}`)
          ? { destination }
          : { destination, secret: "whsec_made-by-the-api_0123456789" };
        if (key) replays.set(`w:${key}`, answer);
        return json(answer, 201);
      }
      case "POST /integrations/dst_hook/rotate-secret":
        return json({
          destination: { id: "dst_hook", kind: "webhook" },
          secret: "whsec_rotated-by-the-api_9876543210",
        });
      default:
        return fail(404, "not_found", "No such endpoint.");
    }
  }

  const server = Bun.serve({
    port: 0,
    async fetch(req) {
      const url = new URL(req.url);
      const text = await req.text();
      const call: Seen = {
        method: req.method,
        path: url.pathname,
        query: Object.fromEntries(url.searchParams),
        headers: Object.fromEntries(req.headers),
        body: text ? JSON.parse(text) : undefined,
      };
      seen.push(call);
      const res = url.pathname.startsWith("/api/v1/device/")
        ? device(call)
        : call.headers.authorization === `Bearer ${TOKEN}`
          ? route(call)
          : fail(
              401,
              "unauthenticated",
              "The token is invalid, expired or revoked.",
            );
      const i = faults.findIndex(
        (f) => f.match === `${call.method} ${call.path}`,
      );
      if (i < 0) return res;
      const f = faults.splice(i, 1)[0];
      return fail(
        f.status,
        f.status === 429 ? "rate_limited" : "unavailable",
        f.message ?? "Try again later.",
        f.headers,
      );
    },
  });
  api.url = `http://127.0.0.1:${server.port}`;
  api.reset();
  return api;
}
