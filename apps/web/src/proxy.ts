import { NextResponse, type NextRequest } from "next/server";
import { sessionToken } from "@/lib/cookies";
import { isIndexable } from "@/lib/site";

const DEMO = /^\/demo(\/|$)/;
const SIGNED_IN = /^\/(dashboard(\/|$)|onboarding$)/;

/**
 * - /demo is the stand-in customer app. In production it exists only when DEMO_PUBLIC_KEY names a project key.
 * - /dashboard and /onboarding need a session. This is only the optimistic check (is there a cookie at
 *   all); every page and action still has the API verify the token.
 */
function gate(request: NextRequest): NextResponse {
  const { pathname, search } = request.nextUrl;
  if (DEMO.test(pathname)) {
    return process.env.NODE_ENV === "production" && !process.env.DEMO_PUBLIC_KEY
      ? new NextResponse(null, { status: 404 })
      : NextResponse.next();
  }
  if (SIGNED_IN.test(pathname) && !sessionToken(request.cookies)) {
    const login = new URL("/login", request.url);
    login.searchParams.set("next", `${pathname}${search}`);
    return NextResponse.redirect(login);
  }
  return NextResponse.next();
}

/**
 * Every response also gets X-Robots-Tag: noindex on any host but the canonical one (app., dev. and preprod. duplicate
 * the public site). It is decided here, per request from SITE_URL, because next.config headers are fixed at build
 * time and one build serves every environment.
 */
export function proxy(request: NextRequest) {
  const response = gate(request);
  if (!isIndexable()) response.headers.set("X-Robots-Tag", "noindex");
  return response;
}

export const config = {
  // Everything but the hashed build assets, which are not pages.
  matcher: ["/((?!_next/static).*)"],
};
