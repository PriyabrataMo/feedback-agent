import type { MetadataRoute } from "next";
import { SITE_URL } from "@/lib/site";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      allow: "/",
      // /docs-md is where the proxy sends /docs/<page>.md: the same pages, under no address worth indexing.
      disallow: ["/dashboard", "/demo", "/api/", "/docs-md/"],
    },
    sitemap: `${SITE_URL}/sitemap.xml`,
  };
}
