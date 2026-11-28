import { NextResponse, type NextRequest } from "next/server";
import {
  OAUTH_COOKIE,
  OAUTH_SECONDS,
  appOrigin,
  authorizeUrl,
  googleConfigured,
  newAttempt,
} from "@/lib/server/google";
import { safeNext } from "@/lib/platform";

/** Starts Google sign-in: remembers state, PKCE verifier and nonce in a short-lived cookie. */
export async function GET(request: NextRequest) {
  const origin = appOrigin(request.nextUrl.origin);
  if (!googleConfigured()) {
    return NextResponse.redirect(`${origin}/login?error=google_not_configured`);
  }
  const attempt = newAttempt(
    safeNext(request.nextUrl.searchParams.get("next")),
  );
  const response = NextResponse.redirect(authorizeUrl(attempt, origin));
  response.cookies.set(OAUTH_COOKIE, JSON.stringify(attempt), {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/api/auth/google",
    maxAge: OAUTH_SECONDS,
  });
  return response;
}
