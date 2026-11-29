import "server-only";

import { cookies, headers } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { cookie, sessionToken } from "@/lib/cookies";

/**
 * The dashboard session. The API issues an opaque token at sign-in; this server keeps it in an httpOnly
 * cookie (named in lib/cookies.ts) and attaches it to every API call, so the token never reaches browser JavaScript.
 * The cookie lasts as long as the API's session lifetime; the API is the authority and may end a session sooner.
 */
const SESSION_SECONDS = 60 * 60 * 24 * 7;

/** A runtime setting: read per call, so one build serves every environment. Never falls back to localhost in production. */
export function envUrl(...names: string[]): string {
  for (const name of names) {
    const value = process.env[name]?.replace(/\/+$/, "");
    if (value) return value;
  }
  if (process.env.NODE_ENV === "production") {
    throw new Error(`${names[0]} is not set`);
  }
  return "http://localhost:8000";
}

/** Where this server reaches the API. */
export const apiBase = () =>
  `${envUrl("SHOWBUG_API_URL", "PUBLIC_API_URL", "NEXT_PUBLIC_API_URL")}/api/v1`;

export class PlatformError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    /** Seconds to wait before trying again, when the API said (Retry-After). */
    readonly retryAfter: number | null = null,
  ) {
    super(`API ${status} ${code}`);
  }
}

export async function readToken(): Promise<string | null> {
  return sessionToken(await cookies());
}

export const sessionCookieOptions = () =>
  ({
    httpOnly: true,
    sameSite: "lax",
    secure: cookie.secure,
    path: "/",
    maxAge: SESSION_SECONDS,
  }) as const;

/** An expired copy of a session cookie. It repeats the attributes: a browser ignores a `__Host-` cookie without them. */
export const expiredSessionCookie = () => ({
  ...sessionCookieOptions(),
  maxAge: 0,
});

/** Only callable from a Server Action or Route Handler. */
export async function writeToken(token: string): Promise<void> {
  const jar = await cookies();
  jar.set(cookie.session, token, sessionCookieOptions());
  if (cookie.legacy !== cookie.session)
    jar.set(cookie.legacy, "", expiredSessionCookie());
}

/** Only callable from a Server Action or Route Handler. Clears the legacy name too, or it would keep the visitor signed in. */
export async function clearToken(): Promise<void> {
  const jar = await cookies();
  for (const name of new Set([cookie.session, cookie.legacy])) {
    jar.set(name, "", expiredSessionCookie());
  }
}

/**
 * The visitor's address, for a call whose API route limits by client address. Caddy sets `X-Forwarded-For` to the
 * connecting address and replaces whatever the browser sent; without this the API sees only this server's.
 */
export async function visitorAddress(): Promise<Record<string, string>> {
  const first = (await headers()).get("x-forwarded-for")?.split(",")[0]?.trim();
  return first ? { "x-forwarded-for": first } : {};
}

type Call = {
  method?: string;
  body?: unknown;
  token?: string | null;
  headers?: Record<string, string>;
};

/** The API answers `{error: {code, message}}`; the widget API's older `{error: "<code>"}` is read too. */
const errorCode = (error: unknown): string => {
  if (typeof error === "string") return error;
  const code = (error as { code?: unknown } | null)?.code;
  return typeof code === "string" ? code : "internal";
};

/** One API call. Throws PlatformError for any non-2xx answer; returns undefined for 204. */
export async function call<T>(path: string, init: Call = {}): Promise<T> {
  const headers: Record<string, string> = {
    accept: "application/json",
    ...init.headers,
  };
  if (init.token) headers.authorization = `Bearer ${init.token}`;
  if (init.body !== undefined) headers["content-type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`${apiBase()}${path}`, {
      method: init.method ?? "GET",
      headers,
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      cache: "no-store",
    });
  } catch {
    throw new PlatformError(503, "api_unreachable");
  }
  if (res.status === 204) return undefined as T;
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as {
      error?: unknown;
    } | null;
    const wait = Number(res.headers.get("retry-after"));
    throw new PlatformError(
      res.status,
      errorCode(body?.error),
      Number.isFinite(wait) && wait > 0 ? wait : null,
    );
  }
  return (await res.json()) as T;
}

/**
 * An API call as the signed-in user. No session, or one the API no longer accepts, sends the visitor to
 * the sign-in page (which carries on to `next` afterwards).
 */
export async function authed<T>(path: string, init: Call = {}): Promise<T> {
  const token = await readToken();
  if (!token) redirect("/login");
  try {
    return await call<T>(path, { ...init, token });
  } catch (error) {
    if (error instanceof PlatformError && error.status === 401) {
      redirect("/login?error=unauthenticated");
    }
    throw error;
  }
}

/** A read for a page: something absent (or not the caller's) is the 404 page. */
export async function load<T>(path: string): Promise<T> {
  try {
    return await authed<T>(path);
  } catch (error) {
    if (error instanceof PlatformError && error.status === 404) notFound();
    throw error;
  }
}

/** One path segment. "." and ".." would be resolved away by fetch and re-target the call, so they become a 404. */
export const seg = (value: string) =>
  /^\.{1,2}$/.test(value) ? "_" : encodeURIComponent(String(value));
