import { afterEach, expect, test } from "bun:test";
import { NextRequest } from "next/server";
import { cookie, cookieNames, sessionToken } from "../src/lib/cookies";
import { proxy } from "../src/proxy";

const jar = (values: Record<string, string>) => ({
  get: (name: string) =>
    name in values ? { value: values[name]! } : undefined,
});

const env = { app: process.env.APP_URL, node: process.env.NODE_ENV };
afterEach(() => {
  if (env.app === undefined) delete process.env.APP_URL;
  else process.env.APP_URL = env.app;
  (process.env as Record<string, string | undefined>).NODE_ENV = env.node;
});

/** The module as a server started with this APP_URL would see it: a query string makes a fresh instance. */
async function loadWith(appUrl: string | undefined) {
  if (appUrl === undefined) delete process.env.APP_URL;
  else process.env.APP_URL = appUrl;
  return (await import(
    `../src/lib/cookies?app_url=${encodeURIComponent(appUrl ?? "unset")}`
  )) as typeof import("../src/lib/cookies");
}

test("over https the names carry the __Host- prefix and the cookies are Secure", () => {
  expect(cookieNames(true)).toEqual({
    session: "__Host-sb_session",
    oauth: "__Host-sb_oauth",
    legacy: "sb_session",
    secure: true,
  });
});

test("without https the names stay plain: a browser drops a __Host- cookie that arrives over http", () => {
  const plain = cookieNames(false);
  expect([plain.session, plain.oauth]).toEqual(["sb_session", "sb_oauth"]);
});

test("without https, Secure follows the production build as it always did", () => {
  const set = (value: string) =>
    ((process.env as Record<string, string | undefined>).NODE_ENV = value);
  set("production");
  expect(cookieNames(false).secure).toBe(true);
  set("development");
  expect(cookieNames(false).secure).toBe(false);
});

test("the prefix follows APP_URL: https gets it; unset, http and localhost do not", async () => {
  expect((await loadWith("https://app.showbugai.com")).cookie.session).toBe(
    "__Host-sb_session",
  );
  expect((await loadWith("https://app.showbugai.com")).cookie.oauth).toBe(
    "__Host-sb_oauth",
  );
  for (const appUrl of [undefined, "", "http://localhost:3011", "http://dev"]) {
    expect((await loadWith(appUrl)).cookie.session).toBe("sb_session");
  }
});

test("a session that only has the legacy cookie is still found, so the deploy signs nobody out", () => {
  const names = cookieNames(true);
  expect(sessionToken(jar({ sb_session: "old-token" }), names)).toBe(
    "old-token",
  );
});

test("the current cookie wins over a legacy one", () => {
  const names = cookieNames(true);
  expect(
    sessionToken(jar({ "__Host-sb_session": "new", sb_session: "old" }), names),
  ).toBe("new");
});

test("no cookie, or an empty one, is no session", () => {
  const names = cookieNames(true);
  expect(sessionToken(jar({}), names)).toBeNull();
  expect(
    sessionToken(jar({ "__Host-sb_session": "", sb_session: "" }), names),
  ).toBeNull();
});

test("the plain names are one cookie, not two", () => {
  expect(sessionToken(jar({ sb_session: "t" }), cookieNames(false))).toBe("t");
  expect(cookie.legacy).toBe("sb_session");
});

const dashboard = (cookies?: string) =>
  new NextRequest("http://localhost/dashboard/org_1?tab=x", {
    headers: cookies ? { cookie: cookies } : {},
  });

test("the proxy lets a signed-in request through and sends a visitor without a session to sign in", () => {
  const through = proxy(dashboard(`${cookie.session}=tok`));
  expect(through.headers.get("x-middleware-next")).toBe("1");
  const redirected = proxy(dashboard());
  expect(redirected.status).toBe(307);
  expect(redirected.headers.get("location")).toBe(
    "http://localhost/login?next=%2Fdashboard%2Forg_1%3Ftab%3Dx",
  );
});

test("the proxy accepts the legacy cookie too", () => {
  expect(
    proxy(dashboard("sb_session=tok")).headers.get("x-middleware-next"),
  ).toBe("1");
});
