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

const SESSIONS = [1, 2, 3, 4, 5].map((n) => ({
  id: `ses_${n}`,
  projectId: "prj_1",
  status: "ended",
  ticketStatus: "created",
  startedAt: `2026-11-0${n}T10:00:00Z`,
  url: `https://demo.test/page/${n}`,
}));

const json = (
  data: unknown,
  status = 200,
  headers: Record<string, string> = {},
) => Response.json(data, { status, headers });
const fail = (status: number, code: string, message: string, headers = {}) =>
  json({ error: { code, message } }, status, headers);

export function fakeApi() {
  const seen: Seen[] = [];
  const faults: Fault[] = [];
  const projects = new Map<string, Row>();
  const replays = new Map<string, Row>();
  const connections = new Map<string, Row>();

  const api = {
    url: "",
    seen,
    faults,
    projects,
    /** Answer every authenticated request with {}: for tests that only look at what was sent. */
    echo: false,
    reset() {
      seen.length = 0;
      faults.length = 0;
      replays.clear();
      connections.clear();
      api.echo = false;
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
            publicKey: "pk_demo",
            label: "Default",
            status: "active",
          },
        ],
      });
    },
    stop: () => server.stop(true),
  };

  function route(c: Seen): Response {
    const path = c.path.replace(/^\/api\/v1/, "");
    const body = (c.body ?? {}) as Row;
    if (api.echo) return json({});
    if (path === "/me") return json(ME);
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
      const project = {
        id: `prj_${projects.size + 1}`,
        name: body.name,
        status: "active",
        allowedOrigins: body.allowedOrigins ?? [],
        keys: [],
      };
      projects.set(project.id, project);
      if (key) replays.set(key, project);
      return json(project, 201);
    }
    if (path === "/orgs/org_1/sessions") {
      const start = c.query.cursor ? Number(c.query.cursor.slice(1)) : 0;
      const end = start + Number(c.query.limit ?? 200);
      return json({
        sessions: SESSIONS.slice(start, end),
        nextCursor: end < SESSIONS.length ? `c${end}` : null,
      });
    }
    // An organisation connects Linear or GitHub once; a project's integration then sends through it.
    if (path === "/orgs/org_1/connections" && c.method === "GET")
      return json({ connections: [...connections.values()] });
    const connect = path.match(
      /^\/orgs\/org_1\/connections\/(linear\/api-key|github\/pat)$/,
    );
    if (connect && c.method === "POST") {
      const kind = connect[1].startsWith("linear") ? "linear" : "github";
      const connection = {
        id: `con_${connections.size + 1}`,
        kind,
        auth: kind === "linear" ? "api_key" : "pat",
        status: "active",
        account: { name: kind === "linear" ? "Acme" : "acme" },
      };
      connections.set(connection.id, connection);
      return json(connection, 201);
    }
    if (c.method === "DELETE" && path === "/orgs/org_1/members/usr_2")
      return new Response(null, { status: 204 });
    const m = path.match(/^\/orgs\/org_1\/projects\/(\w+)(\/.*)?$/);
    if (!m) return fail(404, "not_found", "No such endpoint.");
    const project = projects.get(m[1]);
    if (!project) return fail(404, "not_found", "Project not found.");
    const origins = project.allowedOrigins as string[];
    const keys = project.keys as Row[];
    switch (`${c.method} ${m[2] ?? ""}`) {
      case "GET ":
        return json(project);
      case "PATCH ":
        Object.assign(project, body);
        return json(project);
      case "GET /keys":
        return json({ keys });
      case "POST /keys": {
        const key = {
          id: `key_${keys.length + 1}`,
          publicKey: "pk_new",
          label: body.label ?? null,
          status: "active",
        };
        keys.push(key);
        return json(key, 201);
      }
      case "DELETE /keys/key_1":
        Object.assign(keys[0], { status: "revoked" });
        return json(keys[0]);
      case "POST /integrations": {
        const connection = connections.get(String(body.connectionId));
        if (!connection || connection.kind !== body.kind)
          return fail(
            422,
            "invalid",
            "connectionId is not a connection of this kind.",
          );
        const target = body.kind === "linear" ? body.teamId : body.repo;
        return json(
          {
            id: "dst_1",
            kind: body.kind,
            status: target ? "active" : "setup",
            connection,
          },
          201,
        );
      }
      case "GET /origins":
        return json({ origins });
      case "POST /origins":
        if (!origins.includes(String(body.origin)))
          origins.push(String(body.origin));
        return json({ origins });
      case "DELETE /origins":
        project.allowedOrigins = origins.filter((o) => o !== c.query.origin);
        return json({ origins: project.allowedOrigins });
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
      const res =
        call.headers.authorization === `Bearer ${TOKEN}`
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
