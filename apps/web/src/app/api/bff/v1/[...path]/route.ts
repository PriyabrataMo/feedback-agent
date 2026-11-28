import type { NextRequest } from "next/server";
import { messageFor } from "@/lib/platform";
import { READABLE, READABLE_PARAMS } from "@/lib/query/queries";
import { PlatformError, call, readToken } from "@/lib/server/session";

const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

/** The answer in the API's own error shape, so the browser reads one kind of failure. */
const failure = (status: number, code: string) =>
  Response.json(
    { error: { code, message: messageFor(code) } },
    { status, headers: { "cache-control": "private, no-store" } },
  );

/**
 * The browser's reads of the dashboard API (lib/query). It holds no token: this adds the signed-in user's
 * and forwards one of the reads listed in lib/query/queries.ts (READABLE), nothing else. The API still
 * decides what that user may see.
 */
export async function GET(
  request: NextRequest,
  ctx: { params: Promise<{ path: string[] }> },
) {
  const { path } = await ctx.params;
  const target = `/${path.join("/")}`;
  if (!READABLE.some((shape) => shape.test(target))) {
    return failure(404, "not_found");
  }
  const params = new URLSearchParams();
  for (const name of READABLE_PARAMS) {
    const value = request.nextUrl.searchParams.get(name);
    if (value === null) continue;
    if (!ID.test(value)) return failure(400, "invalid");
    params.set(name, value);
  }
  const token = await readToken();
  if (!token) return failure(401, "unauthenticated");
  try {
    const data = await call(`${target}${params.size ? `?${params}` : ""}`, {
      token,
    });
    return Response.json(data, {
      headers: { "cache-control": "private, no-store" },
    });
  } catch (error) {
    if (error instanceof PlatformError) {
      return failure(error.status, error.code);
    }
    throw error;
  }
}
