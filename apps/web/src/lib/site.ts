// The one host search engines should index. app., dev. and preprod. serve the same pages, so they
// point their canonical links here and send noindex.
export const CANONICAL_URL = "https://showbugai.com";

/**
 * Where this deployment is served from (SITE_URL): the docs' loader URL and whether search engines may index it.
 * Read per call, never at build time, so one web image serves every environment. Unset, it is the public site in
 * production (the apex on Vercel sets nothing) and the local server in development.
 */
export function siteUrl(): string {
  const set = process.env.SITE_URL?.trim().replace(/\/+$/, "");
  if (set) return set;
  return process.env.NODE_ENV === "production"
    ? CANONICAL_URL
    : "http://localhost:3000";
}

/** Only the canonical host is indexed; every other one sends X-Robots-Tag: noindex (src/proxy.ts). */
export const isIndexable = () => siteUrl() === CANONICAL_URL;
export const SITE_NAME = "Showbug";
export const SITE_TITLE = "Voice Bug Reporting Widget for SaaS | Showbug";
// Kept under ~160 characters so search results don't truncate it.
export const SITE_DESCRIPTION =
  "Customers click Report a problem and talk. Showbug asks follow-up questions and files a bug report with replay, video, transcript and console logs.";
// Bump when the landing page content changes meaningfully (feeds sitemap lastmod).
export const SITE_UPDATED = "2026-11-29";
