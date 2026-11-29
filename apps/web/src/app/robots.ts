import type { MetadataRoute } from "next";
import { CANONICAL_URL, INDEXABLE } from "@/lib/site";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      allow: "/",
      // Signed-in and sign-in-flow pages also send noindex; these are never worth a crawl.
      disallow: ["/dashboard", "/demo", "/api/", "/integrations/", "/device"],
    },
    // Other hosts send X-Robots-Tag: noindex (next.config.ts) and list no sitemap.
    ...(INDEXABLE && { sitemap: `${CANONICAL_URL}/sitemap.xml` }),
  };
}
