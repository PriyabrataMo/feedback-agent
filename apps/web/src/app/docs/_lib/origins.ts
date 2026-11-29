/**
 * This environment's own addresses, for the docs' examples. Both are baked in at build time (one image per
 * environment: infra/aws/server/web.Dockerfile), so the docs pages stay static, their code is in the HTML the
 * server sends, and an example works against the environment that serves it (a token works only in its own).
 */
const trimmed = (url: string | undefined) =>
  url?.trim().replace(/\/+$/, "") || undefined;

const PRODUCTION = process.env.NODE_ENV === "production";

/** The API customers call. Production's when a build is given none, as the public site is. */
export const API_ORIGIN =
  trimmed(process.env.NEXT_PUBLIC_API_URL) ??
  (PRODUCTION ? "https://api.showbugai.com" : "http://localhost:8000");

/** Where this web app is served from: the loader's origin and the dashboard's. */
export const WEB_ORIGIN =
  trimmed(process.env.NEXT_PUBLIC_SITE_URL) ??
  (PRODUCTION ? "https://showbugai.com" : "http://localhost:3000");
