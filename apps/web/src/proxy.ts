import { NextResponse, type NextRequest } from "next/server";
import { markdownSlug } from "@/lib/accept";
import { sessionToken } from "@/lib/cookies";

/**
 * - /docs/<page>.md, and /docs and /docs/<page> for a request whose Accept prefers Markdown, are answered with the page
 *   as Markdown (app/docs-md): the docs are readable by agents without scraping HTML. Browsers still get the page.
 * - /demo is the stand-in customer app. In production it exists only when DEMO_PUBLIC_KEY names a project key.
 * - /dashboard and /onboarding need a session. This is only the optimistic check (is there a cookie at
 *   all); every page and action still has the API verify the token.
 */
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (pathname === "/docs" || pathname.startsWith("/docs/")) {
    const slug = markdownSlug(pathname, request.headers.get("accept"));
    if (slug === null) return NextResponse.next();
    const target = request.nextUrl.clone();
    target.pathname = `/docs-md/${slug}`;
    return NextResponse.rewrite(target);
  }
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
  matcher: [
    "/docs",
    "/docs/:path*",
    "/demo/:path*",
    "/dashboard/:path*",
    "/onboarding",
  ],
};
