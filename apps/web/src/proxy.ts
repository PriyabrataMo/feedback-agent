import { NextResponse, type NextRequest } from "next/server";
import { sessionToken } from "@/lib/cookies";

/**
 * - /demo is the stand-in customer app. In production it exists only when DEMO_PUBLIC_KEY names a project key.
 * - /dashboard and /onboarding need a session. This is only the optimistic check (is there a cookie at
 *   all); every page and action still has the API verify the token.
 */
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (pathname.startsWith("/demo")) {
    return process.env.NODE_ENV === "production" && !process.env.DEMO_PUBLIC_KEY
      ? new NextResponse(null, { status: 404 })
      : NextResponse.next();
  }
  if (!sessionToken(request.cookies)) {
    const login = new URL("/login", request.url);
    login.searchParams.set("next", `${pathname}${search}`);
    return NextResponse.redirect(login);
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/demo/:path*", "/dashboard/:path*", "/onboarding"],
};
