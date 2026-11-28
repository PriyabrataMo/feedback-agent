import type { NextRequest } from "next/server";
import { API_BASE, readToken } from "@/lib/server/session";

const ID = /^[A-Za-z0-9_-]{1,80}$/;
const PASSED = [
  "content-type",
  "content-length",
  "content-range",
  "accept-ranges",
];

/**
 * The session player runs in the browser, which holds no API token. This forwards exactly two reads
 * (a session's replay events and its recording) with the signed-in user's token; the API still decides
 * whether that user may see the session. Range is passed through so the video can seek.
 */
export async function GET(
  request: NextRequest,
  ctx: RouteContext<"/api/bff/orgs/[orgId]/sessions/[sessionId]/[kind]">,
) {
  const { orgId, sessionId, kind } = await ctx.params;
  if (
    !ID.test(orgId) ||
    !ID.test(sessionId) ||
    (kind !== "events" && kind !== "media")
  ) {
    return Response.json({ error: "not_found" }, { status: 404 });
  }
  const token = await readToken();
  if (!token)
    return Response.json({ error: "unauthenticated" }, { status: 401 });

  const headers: Record<string, string> = { authorization: `Bearer ${token}` };
  const range = request.headers.get("range");
  if (range) headers.range = range;

  const upstream = await fetch(
    `${API_BASE}/orgs/${orgId}/sessions/${sessionId}/${kind}`,
    { headers, cache: "no-store", signal: request.signal },
  ).catch(() => null);
  if (!upstream) {
    return Response.json({ error: "api_unreachable" }, { status: 502 });
  }

  const out = new Headers({
    "cache-control": "private, no-store",
    "x-content-type-options": "nosniff",
  });
  for (const name of PASSED) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers: out });
}
