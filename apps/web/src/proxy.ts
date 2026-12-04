import { NextResponse, type NextRequest } from "next/server";
import { sessionToken } from "@/lib/cookies";
import { demoEnabled } from "@/lib/demo-enabled";
import { isIndexable } from "@/lib/site";

const DEMO = /^\/demo(\/|$)/;
const SIGNED_IN = /^\/(dashboard(\/|$)|onboarding$)/;

/**
 * - /demo is the public demo (docs/public-demo.md). In production it exists only when DEMO_PUBLIC_KEY names the demo
 *   project's key and PUBLIC_API_URL says where the API is.
 * - /dashboard and /onboarding need a session. This is only the optimistic check (is there a cookie at
 *   all); every page and action still has the API verify the token.
 */
function gate(request: NextRequest): NextResponse {
  const { pathname, search } = request.nextUrl;
  if (DEMO.test(pathname)) {
    return demoEnabled(process.env)
      ? NextResponse.next()
      : new NextResponse(null, { status: 404 });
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
