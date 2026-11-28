import path from "node:path";
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // For the container on the EC2 box (infra/aws/server/web.Dockerfile). Vercel ignores it.
  output: "standalone",
  outputFileTracingRoot: path.join(__dirname, "../.."),
  /* config options here */
  cacheComponents: true,
  partialPrefetching: true,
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
