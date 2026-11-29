import path from "node:path";
import type { NextConfig } from "next";
import { INDEXABLE } from "./src/lib/site";

// The apex (showbugai.com, on Vercel) serves the marketing site and docs only: it has no Google OAuth
// client or API URL, so sign-in there shows "not configured". Send every signed-in surface to the
// dashboard host, which keeps one OAuth redirect URI and one session cookie. Query strings carry over.
const APP_ORIGIN = "https://app.showbugai.com";
const APEX_HOST = "(www\\.)?showbugai\\.com";
const APP_ROUTES = [
  "/login",
  "/onboarding",
  "/dashboard/:path*",
  "/device",
  "/invite/:path*",
  "/integrations/:path*",
  "/api/auth/:path*",
  "/api/bff/:path*",
];

const nextConfig: NextConfig = {
  // For the container on the EC2 box (infra/aws/server/web.Dockerfile). Vercel ignores it.
  output: "standalone",
  outputFileTracingRoot: path.join(__dirname, "../.."),
  /* config options here */
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  async redirects() {
    return APP_ROUTES.map((source) => ({
      source,
      has: [{ type: "host" as const, value: APEX_HOST }],
      destination: `${APP_ORIGIN}${source}`,
      // Temporary, so browsers don't cache it if the apex ever hosts sign-in itself.
      permanent: false,
    }));
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          // No includeSubDomains here: this app also serves the apex marketing site, where it would bind every
          // subdomain. The Caddyfile adds it for the dashboard and API hosts, which have none.
          { key: "Strict-Transport-Security", value: "max-age=31536000" },
          // Microphone and display capture are left alone: /demo records with the widget.
          {
            key: "Permissions-Policy",
            value: "camera=(), geolocation=(), payment=(), usb=()",
          },
          // app., dev. and preprod. duplicate the public site: keep them out of search results.
          ...(INDEXABLE ? [] : [{ key: "X-Robots-Tag", value: "noindex" }]),
        ],
      },
      {
        // The widget is loaded from customers' own origins, and session.js with a cross-origin import().
        source: "/sdk/:path*",
        headers: [{ key: "Access-Control-Allow-Origin", value: "*" }],
      },
    ];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
