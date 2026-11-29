import { expect, test } from "bun:test";
import nextConfig from "../next.config";

const redirects = await nextConfig.redirects!();

/** The redirect Next would apply to a path on a host, with its params filled in, or null. */
function redirectFor(host: string, path: string): string | null {
  for (const r of redirects) {
    const hostRule = r.has?.find((h) => h.type === "host");
    if (hostRule && !new RegExp(`^${hostRule.value}$`).test(host)) continue;
    const base = r.source.replace("/:path*", "");
    if (path === base) return r.destination.replace("/:path*", "");
    if (r.source.endsWith("/:path*") && path.startsWith(`${base}/`))
      return r.destination.replace("/:path*", path.slice(base.length));
  }
  return null;
}

test.each([
  ["showbugai.com", "/login", "https://app.showbugai.com/login"],
  ["www.showbugai.com", "/login", "https://app.showbugai.com/login"],
  ["showbugai.com", "/dashboard", "https://app.showbugai.com/dashboard"],
  [
    "showbugai.com",
    "/dashboard/org1/sessions",
    "https://app.showbugai.com/dashboard/org1/sessions",
  ],
  ["showbugai.com", "/invite/abc", "https://app.showbugai.com/invite/abc"],
  [
    "showbugai.com",
    "/api/auth/google/start",
    "https://app.showbugai.com/api/auth/google/start",
  ],
])("%s%s goes to the dashboard host", (host, path, to) => {
  expect(redirectFor(host, path)).toBe(to);
});

test.each([
  ["app.showbugai.com", "/login"],
  ["dev.showbugai.com", "/login"],
  ["preprod.showbugai.com", "/dashboard"],
  ["localhost:3000", "/login"],
  ["showbugai.com", "/"],
  ["showbugai.com", "/docs"],
  ["showbugai.com", "/api/waitlist"],
])("%s%s stays put", (host, path) => {
  expect(redirectFor(host, path)).toBeNull();
});

test("redirects are temporary", () => {
  expect(redirects.every((r) => r.permanent === false)).toBe(true);
});
