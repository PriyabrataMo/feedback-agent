import type { NextRequest } from "next/server";
import { apiBase, readToken } from "@/lib/server/session";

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
 *
 * A finished recording is one object in storage. When the API is set to, it answers `redirect=true` with a
 * short-lived signed link to it, and that is handed on: the browser fetches the video and the replay from
 * storage itself, so neither passes through this server. Anything else is streamed as before.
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
    `${apiBase()}/orgs/${orgId}/sessions/${sessionId}/${kind}?redirect=true`,
    { headers, cache: "no-store", redirect: "manual", signal: request.signal },
  ).catch(() => null);
  if (!upstream) {
    return Response.json({ error: "api_unreachable" }, { status: 502 });
  }
  if (upstream.status === 307) {
    const link = upstream.headers.get("location") ?? "";
    if (!link.startsWith("https://")) {
      return Response.json({ error: "api_unreachable" }, { status: 502 });
    }
    return new Response(null, {
      status: 307,
      headers: { location: link, "cache-control": "private, no-store" },
    });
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
