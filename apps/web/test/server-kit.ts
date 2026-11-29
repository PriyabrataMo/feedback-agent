/**
 * What server code needs around it in bun: stand-ins for `server-only` and `next/headers` (there is no request
 * scope here), a cookie jar and request headers per test, a fetch that records every call, and env vars put back.
 * Bun shares modules and mocks between test files, so these register once; each file calls `reset` after each test
 * and imports the code under test with `await import()` after this module.
 */
import { mock } from "bun:test";
import { cookie } from "../src/lib/cookies";

mock.module("server-only", () => ({}));

type Written = { name: string; value: string; options?: object };
const jar = new Map<string, string>();
/** Every cookie the code under test set through next/headers, in order. */
export const written: Written[] = [];
let incoming = new Headers();

mock.module("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) =>
      jar.has(name) ? { name, value: jar.get(name) } : undefined,
    set: (name: string, value: string, options?: object) => {
      written.push({ name, value, options });
      jar.set(name, value);
    },
  }),
  headers: async () => incoming,
}));

/** The browser's session cookie for the next request. */
export const signIn = (token: string, name = cookie.session) =>
  void jar.set(name, token);

/** The headers the next request arrives with. */
export const arriveWith = (headers: HeadersInit) =>
  void (incoming = new Headers(headers));

export type Sent = {
  url: string;
  method: string;
  headers: Headers;
  body: string | null;
  init: RequestInit;
};
/** Every fetch since the last reset. */
export const sent: Sent[] = [];
const realFetch = globalThis.fetch;

/** From now on fetch is recorded and answered by `answer`; an answer that throws is a network failure. */
export function stubFetch(
  answer: (call: Sent) => Response | Promise<Response>,
) {
  globalThis.fetch = (async (input: string | URL | Request, init = {}) => {
    const call: Sent = {
      url: input instanceof Request ? input.url : String(input),
      method: init.method ?? "GET",
      headers: new Headers(init.headers),
      body: init.body == null ? null : String(init.body),
      init,
    };
    sent.push(call);
    return answer(call);
  }) as typeof fetch;
}

const saved = new Map<string, string | undefined>();
const env = process.env as Record<string, string | undefined>;

/** Sets env vars (undefined unsets one) until the next reset. */
export function setEnv(values: Record<string, string | undefined>) {
  for (const [name, value] of Object.entries(values)) {
    if (!saved.has(name)) saved.set(name, env[name]);
    if (value === undefined) delete env[name];
    else env[name] = value;
  }
}

export function reset() {
  globalThis.fetch = realFetch;
  sent.length = 0;
  written.length = 0;
  jar.clear();
  incoming = new Headers();
  for (const [name, value] of saved) {
    if (value === undefined) delete env[name];
    else env[name] = value;
  }
  saved.clear();
}

/** What Next's redirect() or notFound() threw (its digest), or "" when nothing was thrown. */
export async function thrown(run: () => unknown): Promise<string> {
  try {
    await run();
    return "";
  } catch (error) {
    return String((error as { digest?: unknown }).digest ?? error);
  }
}

/** A seeded generator (mulberry32), so a failing random case can be replayed from its seed. */
export function random(seed: number) {
  let state = seed >>> 0;
  const next = () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const int = (n: number) => Math.floor(next() * n);
  const pick = <T>(items: readonly T[]): T => items[int(items.length)]!;
  return { next, int, pick };
}
