import { NextResponse, type NextRequest } from "next/server";

/**
 * - /demo is the local stand-in customer app; on Vercel (the public deploy) it does not exist.
 * - /dashboard and /onboarding need a session. This is only the optimistic check (is there a cookie at
 *   all); every page and action still has the API verify the token.
 */
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (pathname.startsWith("/demo")) {
    return process.env.VERCEL === "1"
      ? new NextResponse(null, { status: 404 })
      : NextResponse.next();
  }
  if (!request.cookies.has("sb_session")) {
    const login = new URL("/login", request.url);
    login.searchParams.set("next", `${pathname}${search}`);
    return NextResponse.redirect(login);
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/demo/:path*", "/dashboard/:path*", "/onboarding"],
};
