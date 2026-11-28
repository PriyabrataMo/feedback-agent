import "server-only";

import { connection } from "next/server";
import { publicApiUrl, publicOrigin } from "@/lib/server/data";
import type { MarkdownContext } from "./markdown";

const PRODUCTION_API = "https://api.showbugai.com";

/** The API origin that customers call. Production's when this environment does not set one. */
export function apiOrigin(): string {
  try {
    return publicApiUrl();
  } catch {
    return PRODUCTION_API;
  }
}

/**
 * What this request's environment says: where the docs are served and which API they point at. Only a route
 * handler can ask (it reads the request), and asking makes the answer per request, so each environment links to
 * its own origins.
 */
export async function docsContext(): Promise<MarkdownContext> {
  await connection();
  return { site: await publicOrigin(), api: apiOrigin() };
}
