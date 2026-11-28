import { NextResponse, type NextRequest } from "next/server";
import { PlatformError, call, readToken } from "@/lib/server/session";

/**
 * Linear (OAuth) and GitHub (App installation) send the browser back here. The API checks the state was
 * issued to this same signed-in user, exchanges the code server side, and stores the sealed tokens.
 */
export async function GET(
  request: NextRequest,
  { params }: { params: Promise<{ provider: string }> },
) {
  const { provider } = await params;
  const url = request.nextUrl;
  const token = await readToken();
  if (!token) {
    const login = new URL("/login", url);
    login.searchParams.set("next", `${url.pathname}${url.search}`);
    return NextResponse.redirect(login);
  }
  const q = url.searchParams;
  const back = (path: string, notice: string) =>
    NextResponse.redirect(new URL(`${path}?notice=${notice}`, url));
  if (q.get("error")) return back("/dashboard", "provider_refused");
  try {
    const done = await call<{ orgId: string; projectId: string }>(
      "/integrations/oauth/complete",
      {
        method: "POST",
        token,
        body: {
          provider,
          state: q.get("state") ?? "",
          code: q.get("code") ?? "",
          installationId: q.get("installation_id") ?? undefined,
          setupAction: q.get("setup_action") ?? undefined,
        },
      },
    );
    return back(
      `/dashboard/${encodeURIComponent(done.orgId)}/projects/${encodeURIComponent(done.projectId)}/integrations`,
      "connected",
    );
  } catch (error) {
    const code =
      error instanceof PlatformError ? error.code : "provider_unavailable";
    return back("/dashboard", encodeURIComponent(code));
  }
}
