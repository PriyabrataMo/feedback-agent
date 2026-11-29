// Build-time, per environment (infra/aws/server/web.Dockerfile). The docs snippet's loader URL uses it.
export const SITE_URL =
  process.env.NEXT_PUBLIC_SITE_URL ?? "https://showbugai.com";
// The one host search engines should index. app., dev. and preprod. serve the same pages, so they
// point their canonical links here and send noindex.
export const CANONICAL_URL = "https://showbugai.com";
export const INDEXABLE = SITE_URL.replace(/\/+$/, "") === CANONICAL_URL;
export const SITE_NAME = "Showbug";
export const SITE_TITLE = "Voice Bug Reporting Widget for SaaS | Showbug";
// Kept under ~160 characters so search results don't truncate it.
export const SITE_DESCRIPTION =
  "Customers click Report a problem and talk. Showbug asks follow-up questions and files a bug report with replay, video, transcript and console logs.";
// Bump when the landing page content changes meaningfully (feeds sitemap lastmod).
export const SITE_UPDATED = "2026-11-29";
