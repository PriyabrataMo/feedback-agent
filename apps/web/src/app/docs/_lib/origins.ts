import "server-only";

import { connection } from "next/server";
import { publicApiUrl } from "@/lib/server/data";
import { siteUrl } from "@/lib/site";

/**
 * This environment's own addresses, for the docs' examples, so an example works against the environment that
 * serves it (a token works only in its own). They come from the server's env at request time, not from the build:
 * one web image serves every environment. Only the parts that print them wait for the request (WithOrigins); the
 * rest of each docs page is still prerendered.
 */
export type Origins = {
  /** The API customers call. Production's when the environment sets none, as the public site on Vercel does not. */
  api: string;
  /** Where this web app is served from: the loader's origin and the dashboard's. */
  web: string;
};

const PRODUCTION_API = "https://api.showbugai.com";

/** PUBLIC_API_URL; production's when unset in production (publicApiUrl refuses then), the local API in development. */
export function apiOrigin(): string {
  try {
    return publicApiUrl();
  } catch {
    return PRODUCTION_API;
  }
}

export async function origins(): Promise<Origins> {
  await connection();
  return { api: apiOrigin(), web: siteUrl() };
}
