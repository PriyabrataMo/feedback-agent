import { timingSafeEqual } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";
import {
  OAUTH_COOKIE,
  appOrigin,
  exchangeCode,
  type OAuthAttempt,
} from "@/lib/server/google";
import { PlatformError, SESSION_COOKIE, call } from "@/lib/server/session";
import { safeNext, type User } from "@/lib/platform";

const WEEK = 60 * 60 * 24 * 7;

function readAttempt(raw: string | undefined): OAuthAttempt | null {
  try {
    const value = JSON.parse(raw ?? "") as Partial<OAuthAttempt>;
    if (
      typeof value.state === "string" &&
      typeof value.verifier === "string" &&
      typeof value.nonce === "string"
    ) {
      return {
        state: value.state,
        verifier: value.verifier,
        nonce: value.nonce,
        next: safeNext(value.next),
      };
    }
  } catch {
    // Missing or malformed cookie: treated as an expired attempt.
  }
  return null;
}

const same = (a: string, b: string) =>
  a.length === b.length && timingSafeEqual(Buffer.from(a), Buffer.from(b));

/** Google sends the browser back here. Any failure returns to /login with a code, never a stack. */
export async function GET(request: NextRequest) {
  const origin = appOrigin(request.nextUrl.origin);
  const params = request.nextUrl.searchParams;
  const fail = (code: string) => {
    const response = NextResponse.redirect(`${origin}/login?error=${code}`);
    response.cookies.delete({ name: OAUTH_COOKIE, path: "/api/auth/google" });
    return response;
  };

  const attempt = readAttempt(request.cookies.get(OAUTH_COOKIE)?.value);
  const state = params.get("state");
  if (!attempt || !state || !same(state, attempt.state)) {
    return fail("oauth_state");
  }
  const code = params.get("code");
  if (params.get("error") || !code) return fail("oauth_denied");

  const idToken = await exchangeCode(code, attempt, origin);
  if (!idToken) return fail("oauth_exchange");

  let session: { token: string; user: User };
  try {
    session = await call("/auth/google", {
      method: "POST",
      body: { id_token: idToken, nonce: attempt.nonce },
    });
  } catch (error) {
    return fail(error instanceof PlatformError ? error.code : "internal");
  }

  const response = NextResponse.redirect(`${origin}${attempt.next}`);
  response.cookies.delete({ name: OAUTH_COOKIE, path: "/api/auth/google" });
  response.cookies.set(SESSION_COOKIE, session.token, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: WEEK,
  });
  return response;
}
