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
    NextResponse.redirect(
      new URL(`${path}${path.includes("?") ? "&" : "?"}notice=${notice}`, url),
    );
  if (q.get("error")) return back("/dashboard", "provider_refused");
  try {
    const done = await call<{
      orgId: string;
      projectId: string | null;
      connectionId: string;
    }>("/integrations/oauth/complete", {
      method: "POST",
      token,
      body: {
        provider,
        state: q.get("state") ?? "",
        code: q.get("code") ?? "",
        installationId: q.get("installation_id") ?? undefined,
        setupAction: q.get("setup_action") ?? undefined,
      },
    });
    const org = encodeURIComponent(done.orgId);
    // From a project's page, back to it with the new connection to carry on with; from settings, back to settings.
    return done.projectId
      ? back(
          `/dashboard/${org}/projects/${encodeURIComponent(done.projectId)}/integrations?connection=${encodeURIComponent(done.connectionId)}`,
          "connected",
        )
      : back(`/dashboard/${org}/settings/integrations`, "connected");
  } catch (error) {
    const code =
      error instanceof PlatformError ? error.code : "provider_unavailable";
    return back("/dashboard", encodeURIComponent(code));
  }
}
