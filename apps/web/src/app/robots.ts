import type { MetadataRoute } from "next";
import { connection } from "next/server";
import { CANONICAL_URL, isIndexable } from "@/lib/site";

// Built per request: whether this host is indexed comes from the server's env, and one build serves every host.
export default async function robots(): Promise<MetadataRoute.Robots> {
  await connection();
  return {
    rules: {
      userAgent: "*",
      allow: "/",
      // Signed-in and sign-in-flow pages also send noindex; these are never worth a crawl.
      disallow: ["/dashboard", "/demo", "/api/", "/integrations/", "/device"],
    },
    // Other hosts send X-Robots-Tag: noindex (src/proxy.ts) and list no sitemap.
    ...(isIndexable() && { sitemap: `${CANONICAL_URL}/sitemap.xml` }),
  };
}
