/**
 * Cookie names, in a module with no imports so `proxy.ts` can use it too.
 *
 * Over https the names carry the `__Host-` prefix: a browser then refuses the cookie when a sibling subdomain or a
 * plain-http page tries to set it, and the prefix demands Secure, Path=/ and no Domain. It is added only when the app
 * is served over https (APP_URL): a browser silently drops a `__Host-` cookie that arrives over http, so a dev server
 * or a production build on localhost keeps the plain names.
 */
export function cookieNames(https: boolean) {
  const prefix = https ? "__Host-" : "";
  return {
    session: `${prefix}sb_session`,
    oauth: `${prefix}sb_oauth`,
    /**
     * The session cookie's name before the prefix. It is still read, so the deploy that renames it signs nobody out.
     * Delete it, its fallback in `sessionToken` and its clearing in `lib/server/session.ts` seven days after that
     * deploy: the lifetime of a session.
     */
    legacy: "sb_session",
    secure: https || process.env.NODE_ENV === "production",
  };
}

export const cookie = cookieNames(
  (process.env.APP_URL ?? "").startsWith("https://"),
);

type Jar = { get(name: string): { value: string } | undefined };

/** The session token in a request's cookies: under the current name, else under the legacy one. */
export function sessionToken(jar: Jar, names = cookie): string | null {
  return jar.get(names.session)?.value || jar.get(names.legacy)?.value || null;
}
