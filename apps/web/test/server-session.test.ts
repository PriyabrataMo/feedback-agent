import { afterEach, expect, test } from "bun:test";
import { NextRequest } from "next/server";
import {
  arriveWith,
  random,
  reset,
  sent,
  setEnv,
  signIn,
  stubFetch,
  thrown,
  written,
} from "./server-kit";
import { cookie } from "../src/lib/cookies";
import { seg as browserSeg } from "../src/lib/query/queries";
import { proxy } from "../src/proxy";

const session = await import("../src/lib/server/session");
const data = await import("../src/lib/server/data");
const integrations = await import("../src/lib/server/integrations");
const { PlatformError, call } = session;

const API = "http://api.test";
afterEach(reset);
const useApi = () => setEnv({ SHOWBUG_API_URL: API });

/** What a call threw, as its parts. */
async function refusal(run: () => Promise<unknown>) {
  try {
    await run();
  } catch (error) {
    if (!(error instanceof PlatformError)) throw error;
    return {
      status: error.status,
      code: error.code,
      retryAfter: error.retryAfter,
    };
  }
  throw new Error("nothing was thrown");
}

test("a call sends JSON with the token, and only the headers it was given", async () => {
  useApi();
  stubFetch(() => Response.json({ id: "org_1" }, { status: 201 }));
  const created = await call("/orgs", {
    method: "POST",
    body: { name: "Acme" },
    token: "tok_1",
    headers: { "x-forwarded-for": "203.0.113.9" },
  });
  expect(created).toEqual({ id: "org_1" });
  expect(sent[0]!.url).toBe(`${API}/api/v1/orgs`);
  expect(sent[0]!.method).toBe("POST");
  expect(Object.fromEntries(sent[0]!.headers)).toEqual({
    accept: "application/json",
    authorization: "Bearer tok_1",
    "content-type": "application/json",
    "x-forwarded-for": "203.0.113.9",
  });
  expect(sent[0]!.body).toBe('{"name":"Acme"}');
  expect(sent[0]!.init.cache).toBe("no-store");
  await call("/me");
  expect(sent[1]!.method).toBe("GET");
  expect(Object.fromEntries(sent[1]!.headers)).toEqual({
    accept: "application/json",
  });
  expect(sent[1]!.body).toBeNull();
});

test("a 204 is no data", async () => {
  useApi();
  stubFetch(() => new Response(null, { status: 204 }));
  expect(await call("/orgs/o/members/u", { method: "DELETE" })).toBeUndefined();
});

test("a refusal carries the API's code and its Retry-After when that is a wait in seconds", async () => {
  useApi();
  const cases: [
    unknown,
    number,
    Record<string, string>,
    string,
    number | null,
  ][] = [
    [
      { error: { code: "forbidden", message: "x" } },
      403,
      {},
      "forbidden",
      null,
    ],
    [
      { error: "rate_limited" },
      429,
      { "retry-after": "30" },
      "rate_limited",
      30,
    ],
    [
      { error: { code: "rate_limited" } },
      429,
      { "retry-after": "0" },
      "rate_limited",
      null,
    ],
    [{ error: { code: "busy" } }, 503, { "retry-after": "-5" }, "busy", null],
    [{ error: { code: "busy" } }, 503, { "retry-after": "soon" }, "busy", null],
    [{ error: { code: 5 } }, 400, {}, "internal", null],
    [{}, 500, {}, "internal", null],
    [null, 500, {}, "internal", null],
    ["<html>", 502, {}, "internal", null],
  ];
  for (const [body, status, headers, code, retryAfter] of cases) {
    stubFetch(() =>
      typeof body === "string"
        ? new Response(body, { status, headers })
        : Response.json(body, { status, headers }),
    );
    expect(await refusal(() => call("/x"))).toEqual({
      status,
      code,
      retryAfter,
    });
  }
});

test("an API that cannot be reached is a 503 api_unreachable", async () => {
  useApi();
  stubFetch(() => {
    throw new TypeError("fetch failed");
  });
  expect(await refusal(() => call("/me"))).toEqual({
    status: 503,
    code: "api_unreachable",
    retryAfter: null,
  });
});

test("the API's address is the first setting given, without trailing slashes; production never guesses", () => {
  setEnv({
    SHOWBUG_API_URL: "http://a.test///",
    PUBLIC_API_URL: "http://b.test",
  });
  expect(session.apiBase()).toBe("http://a.test/api/v1");
  setEnv({ SHOWBUG_API_URL: "" });
  expect(session.apiBase()).toBe("http://b.test/api/v1");
  // The old build-time name is not read: one image serves every environment.
  setEnv({
    PUBLIC_API_URL: undefined,
    NEXT_PUBLIC_API_URL: "https://baked.example",
  });
  expect(session.apiBase()).toBe("http://localhost:8000/api/v1");
  setEnv({ NODE_ENV: "production" });
  expect(() => session.apiBase()).toThrow("SHOWBUG_API_URL is not set");
});

test("an id put into an API path is one segment, whatever it holds", () => {
  const r = random(5);
  const bits = [
    ".",
    "..",
    "/",
    "\\",
    "%",
    "%2e",
    "%2F",
    "?",
    "#",
    " ",
    "a",
    "é",
    "\u0000",
    "~",
    "'",
  ];
  for (let i = 0; i < 5000; i++) {
    const id = Array.from({ length: 1 + r.int(4) }, () => r.pick(bits)).join(
      "",
    );
    for (const seg of [session.seg, browserSeg]) {
      const path = `/api/v1/orgs/${seg(id)}/projects`;
      const url = new URL(`${API}${path}`);
      expect(url.pathname, JSON.stringify(id)).toBe(path);
      expect(url.search + url.hash).toBe("");
      if (id !== "." && id !== "..")
        expect(decodeURIComponent(seg(id))).toBe(id);
    }
  }
  expect(session.seg("..")).toBe("_");
  expect(browserSeg(".")).toBe("_");
});

test("a page's call without a session, or with one the API ended, goes to sign-in", async () => {
  useApi();
  stubFetch(() =>
    Response.json({ error: { code: "unauthenticated" } }, { status: 401 }),
  );
  expect(await thrown(() => session.authed("/me"))).toContain(";/login;");
  expect(sent).toHaveLength(0);
  signIn("tok_1");
  expect(await thrown(() => session.authed("/me"))).toContain(
    ";/login?error=unauthenticated;",
  );
  expect(sent[0]!.headers.get("authorization")).toBe("Bearer tok_1");
  stubFetch(() =>
    Response.json({ error: { code: "forbidden" } }, { status: 403 }),
  );
  expect(await refusal(() => session.authed("/orgs/o"))).toMatchObject({
    status: 403,
    code: "forbidden",
  });
});

test("a page's read of something absent is the not-found page; another refusal is the page's to show", async () => {
  useApi();
  signIn("tok_1");
  stubFetch(() =>
    Response.json({ error: { code: "not_found" } }, { status: 404 }),
  );
  expect(await thrown(() => session.load("/orgs/o/sessions/s"))).toBe(
    "NEXT_HTTP_ERROR_FALLBACK;404",
  );
  stubFetch(() => Response.json({ error: { code: "busy" } }, { status: 503 }));
  expect(await refusal(() => session.load("/orgs/o"))).toMatchObject({
    status: 503,
  });
});

test("the visitor's address is the first X-Forwarded-For entry, and nothing without one", async () => {
  arriveWith({ "x-forwarded-for": " 203.0.113.9 , 10.0.0.1" });
  expect(await session.visitorAddress()).toEqual({
    "x-forwarded-for": "203.0.113.9",
  });
  arriveWith({ "x-forwarded-for": "" });
  expect(await session.visitorAddress()).toEqual({});
  arriveWith({});
  expect(await session.visitorAddress()).toEqual({});
});

test("signing in keeps the token in an httpOnly cookie for a week; signing out expires every name", async () => {
  await session.writeToken("tok_1");
  expect(written[0]).toEqual({
    name: cookie.session,
    value: "tok_1",
    options: {
      httpOnly: true,
      sameSite: "lax",
      secure: cookie.secure,
      path: "/",
      maxAge: 7 * 24 * 3600,
    },
  });
  expect(await session.readToken()).toBe("tok_1");
  written.length = 0;
  await session.clearToken();
  expect(written.map((w) => w.name).sort()).toEqual(
    [...new Set([cookie.session, cookie.legacy])].sort(),
  );
  for (const w of written) {
    expect(w).toMatchObject({
      value: "",
      options: { maxAge: 0, path: "/", httpOnly: true },
    });
  }
  expect(await session.readToken()).toBeNull();
});

test("the origin customers load the SDK from is APP_URL when set, else the host the visitor used", async () => {
  setEnv({ APP_URL: "https://app.example//" });
  arriveWith({ host: "internal:3000" });
  expect(await data.publicOrigin()).toBe("https://app.example");
  setEnv({ APP_URL: undefined });
  arriveWith({
    "x-forwarded-host": "dash.example",
    "x-forwarded-proto": "https",
    host: "internal:3000",
  });
  expect(await data.publicOrigin()).toBe("https://dash.example");
  arriveWith({ host: "localhost:3000" });
  expect(await data.publicOrigin()).toBe("http://localhost:3000");
  arriveWith({ host: "dash.example" });
  expect(await data.publicOrigin()).toBe("https://dash.example");
  setEnv({
    PUBLIC_API_URL: "https://api.example/",
    NEXT_PUBLIC_API_URL: "https://other.example",
  });
  expect(data.publicApiUrl()).toBe("https://api.example");
  setEnv({ PUBLIC_API_URL: undefined });
  expect(data.publicApiUrl()).toBe("http://localhost:8000");
});

test("an integrations action says why it was refused in the integrations' own words first", async () => {
  const refuse =
    (code: string, retryAfter: number | null = null) =>
    () =>
      Promise.reject(new PlatformError(400, code, retryAfter));
  expect(await integrations.attempt(refuse("webhook_private_address"))).toEqual(
    {
      ok: false,
      error: integrations.MESSAGES.webhook_private_address,
      code: "webhook_private_address",
    },
  );
  expect(await integrations.attempt(refuse("rate_limited", 90))).toEqual({
    ok: false,
    error: "Too many requests. Try again in 2 minutes.",
    code: "rate_limited",
  });
  expect(await integrations.attempt(async () => 7)).toEqual({
    ok: true,
    data: 7,
  });
  expect(
    await thrown(() =>
      integrations.attempt(() => Promise.reject(new Error("boom"))),
    ),
  ).toBe("Error: boom");
});

test("/demo is gone from a production build that names no demo key or API, and needs no session where it is there", () => {
  const demo = () => proxy(new NextRequest("http://localhost/demo/checkout"));
  setEnv({
    NODE_ENV: "production",
    DEMO_PUBLIC_KEY: undefined,
    PUBLIC_API_URL: "https://api.example.com",
  });
  expect(demo().status).toBe(404);
  setEnv({ DEMO_PUBLIC_KEY: "pk_demo_123456", PUBLIC_API_URL: undefined });
  expect(demo().status).toBe(404); // the page would have no API to reach
  setEnv({ PUBLIC_API_URL: "https://api.example.com" });
  expect(demo().headers.get("x-middleware-next")).toBe("1");
  setEnv({ NODE_ENV: "development", DEMO_PUBLIC_KEY: undefined });
  expect(demo().headers.get("x-middleware-next")).toBe("1");
  const onboarding = proxy(new NextRequest("http://localhost/onboarding"));
  expect(onboarding.headers.get("location")).toBe(
    "http://localhost/login?next=%2Fonboarding",
  );
});

test("only the canonical host may be indexed, decided per request from SITE_URL", () => {
  const robotsTag = (path: string) =>
    proxy(new NextRequest(`http://localhost${path}`)).headers.get(
      "x-robots-tag",
    );
  setEnv({ NODE_ENV: "production", SITE_URL: "https://showbugai.com/" });
  expect(robotsTag("/")).toBeNull();
  expect(robotsTag("/dashboard")).toBeNull();
  setEnv({ SITE_URL: "https://dev.showbugai.com" });
  expect(robotsTag("/")).toBe("noindex");
  expect(robotsTag("/docs/install")).toBe("noindex");
  // A redirect to sign in carries it too.
  expect(robotsTag("/dashboard")).toBe("noindex");
  // Unset: the public site in production (Vercel's apex), the local server elsewhere.
  setEnv({ SITE_URL: undefined });
  expect(robotsTag("/")).toBeNull();
  setEnv({ NODE_ENV: "development" });
  expect(robotsTag("/")).toBe("noindex");
});

test("pages outside /demo, /dashboard and /onboarding need no session", () => {
  for (const path of ["/", "/docs/install", "/demonstration", "/dashboards"]) {
    const res = proxy(new NextRequest(`http://localhost${path}`));
    expect(res.headers.get("x-middleware-next")).toBe("1");
  }
});
