import "server-only";

import { createHash, randomBytes } from "node:crypto";
import { cookie } from "@/lib/cookies";

/**
 * Google sign-in, authorization-code flow with PKCE. This server holds the client secret and exchanges
 * the code; the API then verifies the ID token itself (signature, audience, nonce), so a compromised
 * web tier still cannot mint a session for someone else.
 */
export const OAUTH_COOKIE = cookie.oauth;
export const OAUTH_SECONDS = 600;

/** `path: "/"` because the `__Host-` prefix requires it. A deletion (`maxAge: 0`) must repeat every attribute. */
export const oauthCookieOptions = (maxAge: number) =>
  ({
    httpOnly: true,
    sameSite: "lax",
    secure: cookie.secure,
    path: "/",
    maxAge,
  }) as const;

export type OAuthAttempt = {
  state: string;
  verifier: string;
  nonce: string;
  next: string;
};

export const googleConfigured = () =>
  Boolean(process.env.GOOGLE_CLIENT_ID && process.env.GOOGLE_CLIENT_SECRET);

const random = () => randomBytes(32).toString("base64url");

export function newAttempt(next: string): OAuthAttempt {
  return { state: random(), verifier: random(), nonce: random(), next };
}

/** The public origin of this app, for the redirect URI registered with Google. */
export function appOrigin(requestOrigin: string): string {
  return (process.env.APP_URL ?? requestOrigin).replace(/\/+$/, "");
}

const redirectUri = (origin: string) => `${origin}/api/auth/google/callback`;

export function authorizeUrl(attempt: OAuthAttempt, origin: string): string {
  const url = new URL("https://accounts.google.com/o/oauth2/v2/auth");
  url.search = new URLSearchParams({
    client_id: process.env.GOOGLE_CLIENT_ID ?? "",
    redirect_uri: redirectUri(origin),
    response_type: "code",
    scope: "openid email profile",
    state: attempt.state,
    nonce: attempt.nonce,
    code_challenge: createHash("sha256")
      .update(attempt.verifier)
      .digest("base64url"),
    code_challenge_method: "S256",
    prompt: "select_account",
  }).toString();
  return url.toString();
}

/** Exchanges the code for Google's ID token, or returns null when Google refuses. */
export async function exchangeCode(
  code: string,
  attempt: OAuthAttempt,
  origin: string,
): Promise<string | null> {
  const res = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      code,
      client_id: process.env.GOOGLE_CLIENT_ID ?? "",
      client_secret: process.env.GOOGLE_CLIENT_SECRET ?? "",
      redirect_uri: redirectUri(origin),
      grant_type: "authorization_code",
      code_verifier: attempt.verifier,
    }),
    cache: "no-store",
  }).catch(() => null);
  if (!res?.ok) return null;
  const body = (await res.json().catch(() => null)) as {
    id_token?: unknown;
  } | null;
  return typeof body?.id_token === "string" ? body.id_token : null;
}
