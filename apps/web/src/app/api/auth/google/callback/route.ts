import { timingSafeEqual } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";
import {
  OAUTH_COOKIE,
  appOrigin,
  exchangeCode,
  oauthCookieOptions,
  type OAuthAttempt,
} from "@/lib/server/google";
import {
  PlatformError,
  call,
  expiredSessionCookie,
  sessionCookieOptions,
} from "@/lib/server/session";
import { cookie } from "@/lib/cookies";
import { safeNext, type User } from "@/lib/platform";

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

const same = (a: string, b: string) => {
  const [x, y] = [Buffer.from(a), Buffer.from(b)];
  return x.length === y.length && timingSafeEqual(x, y);
};

/** Google sends the browser back here. Any failure returns to /login with a code, never a stack. */
export async function GET(request: NextRequest) {
  const origin = appOrigin(request.nextUrl.origin);
  const params = request.nextUrl.searchParams;
  const fail = (code: string) => {
    const response = NextResponse.redirect(`${origin}/login?error=${code}`);
    response.cookies.set(OAUTH_COOKIE, "", oauthCookieOptions(0));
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
  response.cookies.set(OAUTH_COOKIE, "", oauthCookieOptions(0));
  response.cookies.set(cookie.session, session.token, sessionCookieOptions());
  if (cookie.legacy !== cookie.session) {
    response.cookies.set(cookie.legacy, "", expiredSessionCookie());
  }
  return response;
}
