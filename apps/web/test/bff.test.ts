import { afterEach, expect, test } from "bun:test";
import { NextRequest } from "next/server";
import { random, reset, sent, setEnv, signIn, stubFetch } from "./server-kit";
import { messageFor } from "../src/lib/platform";
import { READABLE_PARAMS } from "../src/lib/query/queries";

const readRoute = await import("../src/app/api/bff/v1/[...path]/route");
const mediaRoute =
  await import("../src/app/api/bff/orgs/[orgId]/sessions/[sessionId]/[kind]/route");

const API = "http://api.test";
afterEach(reset);

/** A read as the browser makes it; `path` is what Next hands the route, segments already decoded. */
function read(path: string[], query = "", headers: HeadersInit = {}) {
  setEnv({ SHOWBUG_API_URL: API });
  const request = new NextRequest(`http://localhost/api/bff/v1/x${query}`, {
    headers,
  });
  return readRoute.GET(request, { params: Promise.resolve({ path }) });
}

function media(
  orgId: string,
  sessionId: string,
  kind: string,
  headers: HeadersInit = {},
) {
  setEnv({ SHOWBUG_API_URL: API });
  const request = new NextRequest("http://localhost/api/bff/media", {
    headers,
  });
  return mediaRoute.GET(request, {
    params: Promise.resolve({ orgId, sessionId, kind }),
  });
}

const answer = (body: unknown = {}, status = 200) =>
  stubFetch(() => Response.json(body, { status }));

test("the pass-throughs only read: they export GET and nothing else", () => {
  expect(Object.keys(readRoute)).toEqual(["GET"]);
  expect(Object.keys(mediaRoute)).toEqual(["GET"]);
});

test("a dashboard read is sent with the user's token, and nothing the browser sent goes with it", async () => {
  signIn("tok_1");
  answer({ projects: [] });
  const res = await read(["orgs", "org_1", "projects"], "", {
    cookie: "sb_session=tok_1; other=1",
    authorization: "Bearer from-a-page-script",
    "x-forwarded-for": "203.0.113.9",
    origin: "https://evil.example",
  });
  expect(res.status).toBe(200);
  expect(await res.json()).toEqual({ projects: [] });
  expect(res.headers.get("cache-control")).toBe("private, no-store");
  expect(sent).toHaveLength(1);
  expect(sent[0]!.url).toBe(`${API}/api/v1/orgs/org_1/projects`);
  expect(sent[0]!.method).toBe("GET");
  expect([...sent[0]!.headers.keys()].sort()).toEqual([
    "accept",
    "authorization",
  ]);
  expect(sent[0]!.headers.get("authorization")).toBe("Bearer tok_1");
});

test("every read the dashboard makes is let through", async () => {
  signIn("tok_1");
  answer();
  for (const path of [
    "me",
    "orgs/org_1/projects",
    "orgs/org_1/members",
    "orgs/org_1/invites",
    "orgs/org_1/audit",
    "orgs/org_1/tokens",
    "orgs/org_1/connections",
    "orgs/org_1/views",
    "orgs/org_1/sessions",
    "orgs/org_1/sessions/counts",
    "orgs/org_1/sessions/ses_1",
    "orgs/org_1/projects/prj_1",
    "orgs/org_1/projects/prj_1/keys",
    "orgs/org_1/projects/prj_1/integrations",
    "orgs/org_1/projects/prj_1/integrations/deliveries",
  ]) {
    expect((await read(path.split("/"))).status, path).toBe(200);
  }
  expect(sent).toHaveLength(15);
});

test("a path that is not one of those reads is refused before anything is sent", async () => {
  signIn("tok_1");
  answer();
  const refused = [
    ["orgs", "org_1", "sessions", "..", "..", "tokens"],
    // An encoded slash arrives decoded inside one segment.
    ["orgs", "org_1", "sessions/../../me"],
    ["orgs", "org_1", "sessions%2F..%2Fme"],
    ["orgs", "..", "me"],
    ["orgs", ".", "projects"],
    ["orgs", "org_1", "projects", "prj_1", "keys", ".."],
    ["https:", "", "evil.example", "me"],
    ["https://evil.example/me"],
    ["", "me"],
    ["me", ""],
    ["Me"],
    ["orgs", "org 1", "projects"],
    ["orgs", "org_1\n", "projects"],
    ["orgs", "_org", "projects"],
    ["orgs", "x".repeat(65), "projects"],
    ["orgs", "org_1", "audit?limit=1"],
    ["orgs", "org_1", "audit#top"],
    // The player's reads have their own route, and only these two.
    ["orgs", "org_1", "sessions", "ses_1", "events"],
    ["orgs", "org_1", "sessions", "ses_1", "media"],
    ["orgs", "org_1", "tokens", "tok_1"],
    ["orgs", "org_1", "sessions", "ses_1", "ticket", "retry"],
    ["orgs", "org_1", "projects", "prj_1", "integrations", "deliveries", "d"],
    ["auth", "logout"],
    ["device", "token"],
    ["integrations", "oauth", "complete"],
    ["storage", "org_1", "media"],
    ["openapi.json"],
    ["mcp"],
  ];
  for (const path of refused) {
    const res = await read(path);
    expect(res.status, path.join("/")).toBe(404);
    expect(await res.json()).toEqual({
      error: { code: "not_found", message: messageFor("not_found") },
    });
  }
  expect(sent).toHaveLength(0);
});

const PIECES = [
  ...["orgs", "org_1", "sessions", "projects", "prj_1", "keys", "me"],
  ...["integrations", "deliveries", "tokens", "members", "counts", "ses_1"],
  ...["..", ".", "", "/", "\\", "%2e", "%2F", "?", "#", "@", ":", " ", "\t"],
  ...["https:", "evil.example", "events", "media", "x".repeat(64), "é"],
];
const SHAPES = [
  ...["me", "orgs/org_1/projects", "orgs/org_1/audit", "orgs/org_1/sessions"],
  ...["orgs/org_1/sessions/ses_1", "orgs/org_1/projects/prj_1/keys"],
  "orgs/org_1/projects/prj_1/integrations/deliveries",
];

/** A real read, bent up to twice: a segment swapped, added, lengthened or dropped. */
function bent(r: ReturnType<typeof random>): string[] {
  const path = r.pick(SHAPES).split("/");
  for (let n = r.int(3); n > 0; n--) {
    const at = r.int(path.length);
    const piece = r.pick(PIECES);
    const how = r.int(4);
    if (how === 0) path[at] = piece;
    else if (how === 1) path.splice(at, 0, piece);
    else if (how === 2) path[at] += piece;
    else if (path.length > 1) path.splice(at, 1);
  }
  return path;
}

test("whatever path a script asks for, what is sent stays a plain read under /api/v1", async () => {
  signIn("tok_1");
  answer();
  const r = random(1);
  let forwarded = 0;
  for (let i = 0; i < 3000; i++) {
    const path = bent(r);
    const before = sent.length;
    const res = await read(path);
    if (sent.length === before) {
      expect(res.status, JSON.stringify(path)).toBe(404);
      continue;
    }
    forwarded++;
    const target = `/${path.join("/")}`;
    const url = new URL(sent.at(-1)!.url);
    expect(url.origin).toBe(API);
    // Exactly the path asked for: nothing was resolved away or re-targeted on the way.
    expect(url.pathname, JSON.stringify(path)).toBe(`/api/v1${target}`);
    expect(target).toMatch(/^(\/[A-Za-z0-9][A-Za-z0-9_-]*)+$/);
  }
  // Both answers were really tried.
  expect(forwarded).toBeGreaterThan(500);
  expect(forwarded).toBeLessThan(2500);
});

test("only the list's own query parameters go through, each as the first value given", async () => {
  signIn("tok_1");
  answer({ sessions: [] });
  const res = await read(
    ["orgs", "org_1", "sessions"],
    "?status=ended&q=a%26token%3Dx&token=abc&org_id=org_2&Status=active" +
      "&cursor=abc_-&limit=50&status=active&__proto__=x",
  );
  expect(res.status).toBe(200);
  const forwarded = new URL(sent[0]!.url).searchParams;
  expect([...forwarded.keys()].sort()).toEqual([
    "cursor",
    "limit",
    "q",
    "status",
  ]);
  expect(forwarded.getAll("status")).toEqual(["ended"]);
  expect(forwarded.get("q")).toBe("a&token=x");
  expect(forwarded.getAll("token")).toEqual([]);
});

test("a list parameter in the wrong shape is a 400, and nothing is sent", async () => {
  signIn("tok_1");
  answer();
  for (const query of [
    "?limit=1e3",
    "?limit=-1",
    "?cursor=a/b",
    "?cursor=a%3Db",
    "?from=yesterday",
    "?to=2040-01-15",
    "?status=cancelled",
    "?project=../orgs",
    "?q=",
    "?q=a%00b",
    `?q=${"x".repeat(101)}`,
  ]) {
    const res = await read(["orgs", "org_1", "sessions"], query);
    expect(res.status, query).toBe(400);
    expect((await res.json()).error.code).toBe("invalid");
  }
  expect(sent).toHaveLength(0);
});

test("any query string a script builds forwards only known names, each in its shape", async () => {
  signIn("tok_1");
  answer();
  const r = random(2);
  const names = [...Object.keys(READABLE_PARAMS), "token", "org", "path"];
  const values = [
    ...["ended", "open", "asc", "me", "none", "50", "prj_1", "urgent"],
    ...["2040-01-15T12:00:00Z", "abc_-", "a b", "../x", "", "%", "\u0007"],
  ];
  for (let i = 0; i < 1000; i++) {
    const query = new URLSearchParams();
    for (let n = r.int(5); n > 0; n--)
      query.append(r.pick(names), r.pick(values));
    const asked = new URLSearchParams(query);
    const before = sent.length;
    const res = await read(["orgs", "org_1", "sessions"], `?${query}`);
    const malformed = Object.entries(READABLE_PARAMS).some(
      ([name, shape]) => asked.has(name) && !shape.test(asked.get(name)!),
    );
    expect(res.status, String(asked)).toBe(malformed ? 400 : 200);
    if (malformed) {
      expect(sent.length).toBe(before);
      continue;
    }
    const forwarded = new URL(sent.at(-1)!.url).searchParams;
    for (const [name, value] of forwarded) {
      expect(READABLE_PARAMS[name]?.test(value), name).toBe(true);
      expect(value).toBe(asked.get(name)!);
    }
    for (const name of Object.keys(READABLE_PARAMS)) {
      expect(forwarded.has(name)).toBe(asked.has(name));
    }
  }
});

test("without a session nothing is sent", async () => {
  answer();
  const res = await read(["me"]);
  expect(res.status).toBe(401);
  expect((await res.json()).error.code).toBe("unauthenticated");
  expect(sent).toHaveLength(0);
});

test("the API's refusal comes back in its shape and words, never cached", async () => {
  signIn("tok_1");
  for (const [status, body, code] of [
    [403, { error: { code: "forbidden", message: "API words" } }, "forbidden"],
    [404, { error: { code: "not_found" } }, "not_found"],
    [401, { error: { code: "unauthenticated" } }, "unauthenticated"],
    [429, { error: "rate_limited" }, "rate_limited"],
    [500, "<html>", "internal"],
  ] as const) {
    stubFetch(() =>
      typeof body === "string"
        ? new Response(body, { status })
        : Response.json(body, { status }),
    );
    const res = await read(["orgs", "org_1", "members"]);
    expect(res.status).toBe(status);
    expect(await res.json()).toEqual({
      error: { code, message: messageFor(code) },
    });
    expect(res.headers.get("cache-control")).toBe("private, no-store");
  }
});

test("an API that cannot be reached is a 503 the dashboard can explain", async () => {
  signIn("tok_1");
  stubFetch(() => {
    throw new TypeError("fetch failed");
  });
  const res = await read(["me"]);
  expect(res.status).toBe(503);
  expect((await res.json()).error).toEqual({
    code: "api_unreachable",
    message: messageFor("api_unreachable"),
  });
});

test("the player's reads carry the user's token and the Range header, and nothing else", async () => {
  signIn("tok_1");
  stubFetch(
    () =>
      new Response("abc", {
        status: 206,
        headers: {
          "content-type": "video/webm",
          "content-length": "3",
          "content-range": "bytes 0-2/10",
          "accept-ranges": "bytes",
          "set-cookie": "sb_session=theirs; Path=/",
          location: "https://evil.example/",
          "access-control-allow-origin": "*",
          "content-disposition": "attachment",
          "x-upstream": "1",
        },
      }),
  );
  const res = await media("org_1", "ses_1", "media", {
    range: "bytes=0-2",
    cookie: "sb_session=tok_1",
    authorization: "Bearer from-a-page-script",
    "x-forwarded-for": "203.0.113.9",
    "if-none-match": '"x"',
  });
  expect(sent).toHaveLength(1);
  expect(sent[0]!.url).toBe(
    `${API}/api/v1/orgs/org_1/sessions/ses_1/media?redirect=true`,
  );
  expect([...sent[0]!.headers.keys()].sort()).toEqual([
    "authorization",
    "range",
  ]);
  expect(sent[0]!.headers.get("authorization")).toBe("Bearer tok_1");
  expect(sent[0]!.headers.get("range")).toBe("bytes=0-2");
  expect(sent[0]!.init.cache).toBe("no-store");
  expect(res.status).toBe(206);
  expect(await res.text()).toBe("abc");
  expect(Object.fromEntries(res.headers)).toEqual({
    "accept-ranges": "bytes",
    "cache-control": "private, no-store",
    "content-length": "3",
    "content-range": "bytes 0-2/10",
    "content-type": "video/webm",
    "x-content-type-options": "nosniff",
  });
});

test("the replay is read without a Range header when the player sends none", async () => {
  signIn("tok_1");
  answer([]);
  const res = await media("org_1", "ses_1", "events");
  expect(res.status).toBe(200);
  expect([...sent[0]!.headers.keys()]).toEqual(["authorization"]);
});

test("anything but events and media, or an id that is not plain, is a 404 before anything is sent", async () => {
  signIn("tok_1");
  answer();
  for (const kind of [
    ...["Events", "MEDIA", "replay", "transcript", "events.json", "media/"],
    ...["..", ".", "", "events?x=1", "media#t", "audit", "%65vents"],
  ]) {
    expect((await media("org_1", "ses_1", kind)).status, kind).toBe(404);
  }
  for (const id of [
    ...["..", ".", "a/b", "a%2Fb", "a\\b", "a b", "a.b", "a:b", "a@b", ""],
    ...["x".repeat(81), "a\u0000", "ses_1/../../tokens", "%2e%2e", "é"],
  ]) {
    expect((await media(id, "ses_1", "media")).status, id).toBe(404);
    expect((await media("org_1", id, "events")).status, id).toBe(404);
  }
  expect(sent).toHaveLength(0);
});

test("whatever ids a script puts in the player's URL, the API is asked for that one session's read", async () => {
  signIn("tok_1");
  answer();
  const r = random(3);
  const id = () =>
    r.int(2)
      ? r.pick(["org_1", "ses_1", "a-B_9", "x".repeat(80)])
      : Array.from({ length: 1 + r.int(3) }, () => r.pick(PIECES)).join("");
  let forwarded = 0;
  for (let i = 0; i < 3000; i++) {
    const [orgId, sessionId] = [id(), id()];
    const kind = r.pick(["events", "media", id()]);
    const before = sent.length;
    const res = await media(orgId, sessionId, kind);
    if (sent.length === before) {
      expect(res.status).toBe(404);
      continue;
    }
    forwarded++;
    const path = `/api/v1/orgs/${orgId}/sessions/${sessionId}/${kind}`;
    expect(new URL(sent.at(-1)!.url).pathname).toBe(path);
    expect(path).toMatch(
      /^\/api\/v1\/orgs\/[\w-]{1,80}\/sessions\/[\w-]{1,80}\/(events|media)$/,
    );
  }
  expect(forwarded).toBeGreaterThan(300);
  expect(forwarded).toBeLessThan(2700);
});

test("the player's reads need a session, and an unreachable API is a 502", async () => {
  answer();
  expect((await media("org_1", "ses_1", "media")).status).toBe(401);
  expect(sent).toHaveLength(0);
  signIn("tok_1");
  stubFetch(() => {
    throw new TypeError("fetch failed");
  });
  const res = await media("org_1", "ses_1", "media");
  expect(res.status).toBe(502);
  expect(await res.json()).toEqual({ error: "api_unreachable" });
});

test("the API's own status comes back for the player: a range it cannot serve, a session it does not show", async () => {
  signIn("tok_1");
  stubFetch(
    () =>
      new Response(null, {
        status: 416,
        headers: { "content-range": "bytes */10" },
      }),
  );
  const unsatisfiable = await media("org_1", "ses_1", "media", {
    range: "bytes=50-",
  });
  expect(unsatisfiable.status).toBe(416);
  expect(unsatisfiable.headers.get("content-range")).toBe("bytes */10");
  answer({ error: { code: "not_found" } }, 404);
  const missing = await media("org_1", "ses_other", "events");
  expect(missing.status).toBe(404);
  expect(await missing.json()).toEqual({ error: { code: "not_found" } });
});
