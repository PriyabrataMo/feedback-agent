import { connection } from "next/server";

/** BUILD_NUMBER as an integer, or null outside a build (local runs, Vercel) or when it is not a whole number. */
function buildNumber(): number | null {
  const raw = process.env.BUILD_NUMBER?.trim() ?? "";
  return /^\d+$/.test(raw) ? Number(raw) : null;
}

/**
 * GET /api/version: which build this web server belongs to (docs/releasing.md), in the same shape as the API's
 * /healthz fields, so a deploy's smoke check can tell the environment runs the build it asked for. The build workflow
 * bakes BUILD_NUMBER and BUILD_COMMIT into the image (infra/aws/server/web.Dockerfile), the same in every environment.
 * Read per request: at build time the values are not in the environment, and a prerendered answer would say null.
 */
export async function GET() {
  await connection();
  return Response.json(
    {
      build: buildNumber(),
      commit: process.env.BUILD_COMMIT?.trim() || null,
    },
    { headers: { "Cache-Control": "no-store" } },
  );
}
