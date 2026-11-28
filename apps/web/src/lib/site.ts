// Build-time, per environment (infra/aws/server/web.Dockerfile). The docs snippet's loader URL uses it.
export const SITE_URL =
  process.env.NEXT_PUBLIC_SITE_URL ?? "https://showbugai.com";
export const SITE_NAME = "Showbug";
export const SITE_TITLE = "AI Bug Reporting Widget for B2B SaaS | Showbug";
// Kept under ~160 characters so search results don't truncate it.
export const SITE_DESCRIPTION =
  "Showbug asks customers follow-up questions while they report a bug, then organizes recordings, browser context, and diagnostics into a structured draft.";
// Bump when the landing page content changes meaningfully (feeds sitemap lastmod).
export const SITE_UPDATED = "2026-10-25";
