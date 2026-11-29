import { afterEach, expect, test } from "bun:test";
import { createHash } from "node:crypto";
import { NextRequest } from "next/server";
import { random, reset, sent, setEnv, stubFetch } from "./server-kit";
import { cookie } from "../src/lib/cookies";
import { safeNext } from "../src/lib/platform";

const startRoute = await import("../src/app/api/auth/google/start/route");
const callbackRoute = await import("../src/app/api/auth/google/callback/route");

const APP = "https://app.example";
const API = "http://api.test";
const TOKEN_URL = "https://oauth2.googleapis.com/token";
afterEach(reset);

const configure = () =>
  setEnv({
    APP_URL: `${APP}/`,
    SHOWBUG_API_URL: API,
    GOOGLE_CLIENT_ID: "cid",
    GOOGLE_CLIENT_SECRET: "secret",
  });

const start = (next?: string) =>
  startRoute.GET(
    new NextRequest(
      `http://internal:3000/api/auth/google/start${next === undefined ? "" : `?next=${encodeURIComponent(next)}`}`,
    ),
  );

const callback = (query: string, cookieHeader?: string) =>
  callbackRoute.GET(
    new NextRequest(`http://internal:3000/api/auth/google/callback${query}`, {
      headers: cookieHeader ? { cookie: cookieHeader } : {},
    }),
  );

type Attempt = { state: string; verifier: string; nonce: string; next: string };
const attemptOf = (res: Response): Attempt =>
  JSON.parse(
    (
      res as unknown as { cookies: { get(n: string): { value: string } } }
    ).cookies.get(cookie.oauth).value,
  );
/** The cookie header the browser sends back: the Set-Cookie value as the browser stores it. */
const cookieOf = (res: Response) =>
  res.headers
    .getSetCookie()
    .find((line) => line.startsWith(`${cookie.oauth}=`))!
    .split(";")[0]!;
const setCookie = (res: Response, name: string) =>
  (
    res as unknown as {
      cookies: { get(n: string): Record<string, unknown> | undefined };
    }
  ).cookies.get(name);

/** Google and the API, answering as they do when all is well; `change` overrides one of them. */
function services(
  change: Partial<Record<"google" | "api", () => Response>> = {},
) {
  stubFetch((call) => {
    if (call.url === TOKEN_URL)
      return change.google?.() ?? Response.json({ id_token: "google.id" });
    if (call.url === `${API}/api/v1/auth/google`)
      return (
        change.api?.() ??
        Response.json({ token: "sess_1", user: { id: "usr_1" } })
      );
    throw new Error(`unexpected fetch ${call.url}`);
  });
}

test("sign-in starts at Google with PKCE and a fresh state and nonce, remembered in a short-lived httpOnly cookie", async () => {
  configure();
  const res = await start("/dashboard/org_1/sessions?status=ended");
  expect(res.status).toBe(307);
  const to = new URL(res.headers.get("location")!);
  expect(`${to.origin}${to.pathname}`).toBe(
    "https://accounts.google.com/o/oauth2/v2/auth",
  );
  const attempt = attemptOf(res);
  expect(Object.fromEntries(to.searchParams)).toEqual({
    client_id: "cid",
    redirect_uri: `${APP}/api/auth/google/callback`,
    response_type: "code",
    scope: "openid email profile",
    state: attempt.state,
    nonce: attempt.nonce,
    code_challenge: createHash("sha256")
      .update(attempt.verifier)
      .digest("base64url"),
    code_challenge_method: "S256",
    prompt: "select_account",
  });
  // The verifier and the client secret never reach the browser's address bar.
  expect(to.href).not.toContain(attempt.verifier);
  expect(to.href).not.toContain("secret");
  for (const value of [attempt.state, attempt.verifier, attempt.nonce]) {
    expect(value).toMatch(/^[A-Za-z0-9_-]{43}$/);
  }
  expect(attempt.next).toBe("/dashboard/org_1/sessions?status=ended");
  expect(setCookie(res, cookie.oauth)).toMatchObject({
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 600,
  });
});

test("no two sign-ins share a state, a verifier or a nonce", async () => {
  configure();
  const seen = new Set<string>();
  for (let i = 0; i < 20; i++) {
    const { state, verifier, nonce } = attemptOf(await start());
    for (const value of [state, verifier, nonce]) seen.add(value);
  }
  expect(seen.size).toBe(60);
});

test("a next that would leave the site is replaced by the dashboard", async () => {
  configure();
  for (const next of [
    ...["//evil.example", "https://evil.example", "/\\evil.example"],
    ...["/\t/evil.example", "/\n/evil.example", "javascript:alert(1)"],
    ...["evil.example", "", "\\\\evil.example"],
  ]) {
    expect(attemptOf(await start(next)).next, next).toBe("/dashboard");
  }
  expect(attemptOf(await start()).next).toBe("/dashboard");
});

test("without Google configured, the visitor is sent back to sign in with the reason", async () => {
  configure();
  setEnv({ GOOGLE_CLIENT_SECRET: undefined });
  const res = await start("/dashboard");
  expect(res.headers.get("location")).toBe(
    `${APP}/login?error=google_not_configured`,
  );
  expect(setCookie(res, cookie.oauth)).toBeUndefined();
});

test("Google's answer becomes a session: the code is exchanged with the verifier, the API checks the token and nonce", async () => {
  configure();
  const begun = await start("/dashboard/org_1");
  const attempt = attemptOf(begun);
  services();
  const res = await callback(
    `?state=${attempt.state}&code=4%2Fabc`,
    cookieOf(begun),
  );
  expect(res.status).toBe(307);
  expect(res.headers.get("location")).toBe(`${APP}/dashboard/org_1`);
  const [google, api] = sent;
  expect(google!.method).toBe("POST");
  expect(Object.fromEntries(new URLSearchParams(google!.body!))).toEqual({
    code: "4/abc",
    client_id: "cid",
    client_secret: "secret",
    redirect_uri: `${APP}/api/auth/google/callback`,
    grant_type: "authorization_code",
    code_verifier: attempt.verifier,
  });
  expect(api!.method).toBe("POST");
  expect(JSON.parse(api!.body!)).toEqual({
    id_token: "google.id",
    nonce: attempt.nonce,
  });
  expect(api!.headers.get("authorization")).toBeNull();
  expect(setCookie(res, cookie.session)).toMatchObject({
    value: "sess_1",
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 7 * 24 * 3600,
  });
  // The attempt is used up.
  expect(setCookie(res, cookie.oauth)).toMatchObject({ value: "", maxAge: 0 });
});

test("an attempt this browser did not start, or that Google refused, ends at sign-in before anything is sent", async () => {
  configure();
  const begun = await start();
  const { state } = attemptOf(begun);
  const jar = cookieOf(begun);
  const bad = (attempt: object) =>
    `${cookie.oauth}=${encodeURIComponent(JSON.stringify(attempt))}`;
  services();
  for (const [query, cookieHeader, code] of [
    [`?state=${state}&code=c`, undefined, "oauth_state"],
    ["?code=c", jar, "oauth_state"],
    [`?state=${"x".repeat(state.length)}&code=c`, jar, "oauth_state"],
    [`?state=${state}x&code=c`, jar, "oauth_state"],
    [`?state=${state}&code=c`, `${cookie.oauth}=not-json`, "oauth_state"],
    [`?state=${state}&code=c`, bad({ state, nonce: "n" }), "oauth_state"],
    [`?state=${state}&error=access_denied`, jar, "oauth_denied"],
    [`?state=${state}`, jar, "oauth_denied"],
  ] as const) {
    const res = await callback(query, cookieHeader);
    expect(res.headers.get("location"), query).toBe(
      `${APP}/login?error=${code}`,
    );
    expect(setCookie(res, cookie.oauth)).toMatchObject({
      value: "",
      maxAge: 0,
    });
    expect(setCookie(res, cookie.session)).toBeUndefined();
  }
  expect(sent).toHaveLength(0);
});

test("a refusal past Google says where it failed, and signs nobody in", async () => {
  configure();
  const begun = await start();
  const query = `?state=${attemptOf(begun).state}&code=c`;
  const cases: [Partial<Record<"google" | "api", () => Response>>, string][] = [
    [
      {
        google: () =>
          Response.json({ error: "invalid_grant" }, { status: 400 }),
      },
      "oauth_exchange",
    ],
    [
      {
        google: () => {
          throw new TypeError("fetch failed");
        },
      },
      "oauth_exchange",
    ],
    [{ google: () => Response.json({ access_token: "a" }) }, "oauth_exchange"],
    [{ google: () => Response.json({ id_token: 42 }) }, "oauth_exchange"],
    [{ google: () => new Response("<html>") }, "oauth_exchange"],
    [
      {
        api: () =>
          Response.json(
            { error: { code: "account_disabled" } },
            { status: 403 },
          ),
      },
      "account_disabled",
    ],
    [
      {
        api: () =>
          Response.json(
            { error: { code: "google_email_unverified" } },
            { status: 400 },
          ),
      },
      "google_email_unverified",
    ],
    [
      {
        api: () => {
          throw new TypeError("fetch failed");
        },
      },
      "api_unreachable",
    ],
  ];
  for (const [change, code] of cases) {
    services(change);
    const res = await callback(query, cookieOf(begun));
    expect(res.headers.get("location"), code).toBe(
      `${APP}/login?error=${code}`,
    );
    expect(setCookie(res, cookie.session)).toBeUndefined();
    expect(setCookie(res, cookie.oauth)).toMatchObject({
      value: "",
      maxAge: 0,
    });
  }
});

test("a next tampered with in the cookie still lands on this site", async () => {
  configure();
  services();
  const attempt = { state: "s".repeat(43), verifier: "v", nonce: "n" };
  for (const next of ["//evil.example", "https://evil.example/x", "/\\x"]) {
    const jar = `${cookie.oauth}=${encodeURIComponent(JSON.stringify({ ...attempt, next }))}`;
    const res = await callback(`?state=${attempt.state}&code=c`, jar);
    expect(res.headers.get("location")).toBe(`${APP}/dashboard`);
  }
});

const BITS = [
  ...["/", "\\", "\t", "\n", "\r", ".", ":", "@", "%", "?", "#", " ", "//"],
  ...["\u0000", "\u001f", "\u007f", " ", " ", "　", "／"],
  ...["∕", "%2f", "%5c", "%09", "http:", "javascript:", "evil.example"],
  ...["a", "dashboard", "org_1", "..", "/.", "\\\\"],
];

test("whatever next a link carries, sign-in only ever sends the visitor to a page of this site", () => {
  const r = random(4);
  let kept = 0;
  for (let i = 0; i < 20_000; i++) {
    const raw =
      (r.int(2) ? "/" : "") +
      Array.from({ length: 1 + r.int(6) }, () => r.pick(BITS)).join("");
    const next = safeNext(raw);
    expect([raw, "/dashboard"]).toContain(next);
    if (next === raw) kept++;
    // As a relative Location (Next's redirect) and appended to the origin (the Google callback).
    expect(new URL(next, `${APP}/login`).origin, JSON.stringify(raw)).toBe(APP);
    expect(new URL(`${APP}${next}`).origin, JSON.stringify(raw)).toBe(APP);
  }
  expect(kept).toBeGreaterThan(2000);
});
