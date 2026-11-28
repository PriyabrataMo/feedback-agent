import path from "node:path";
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // For the container on the EC2 box (infra/aws/server/web.Dockerfile). Vercel ignores it.
  output: "standalone",
  outputFileTracingRoot: path.join(__dirname, "../.."),
  /* config options here */
  cacheComponents: true,
  partialPrefetching: true,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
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
