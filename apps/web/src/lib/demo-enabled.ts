/**
 * Whether the public demo is on in this environment: /demo has a key to embed and an API to reach. src/proxy.ts
 * answers 404 for /demo otherwise, and the landing page and docs hide their "Try the live demo" links.
 */
export function demoEnabled(env: Record<string, string | undefined>): boolean {
  if (env.NODE_ENV !== "production") return true;
  return !!env.DEMO_PUBLIC_KEY?.trim() && !!env.PUBLIC_API_URL?.trim();
}

/**
 * Where "Try the live demo" goes: the standalone demo site (DEMO_SITE_URL, e.g. https://demo.showbugai.com) when set,
 * else the in-app /demo when it is on, else nowhere (no link).
 */
export function demoHref(
  env: Record<string, string | undefined>,
): string | null {
  const site = env.DEMO_SITE_URL?.trim();
  if (site && /^https?:\/\//.test(site)) return site;
  return demoEnabled(env) ? "/demo" : null;
}
