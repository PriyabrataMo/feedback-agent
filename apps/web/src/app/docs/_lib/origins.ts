import "server-only";

import { publicApiUrl } from "@/lib/server/data";

/**
 * The addresses the docs' examples print. Always production's, in every environment, so the docs pages stay
 * fully static and their code is in the HTML the server sends (curl and agents read it without running script).
 * One web image serves every environment, and a per-request address would only reach the page by script.
 */
export type Origins = {
  /** The API customers call. */
  api: string;
  /** Where the loader is served from. */
  web: string;
};

const PRODUCTION_API = "https://api.showbugai.com";

export const DOCS_ORIGINS: Origins = {
  api: PRODUCTION_API,
  web: "https://showbugai.com",
};

/** This environment's API, for /llms.txt (built per request): PUBLIC_API_URL, production's when it is unset. */
export function apiOrigin(): string {
  try {
    return publicApiUrl();
  } catch {
    return PRODUCTION_API;
  }
}
