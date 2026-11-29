import type { MetadataRoute } from "next";
import { DOC_PAGES } from "@/app/docs/_lib/pages";
import { CANONICAL_URL as SITE_URL, SITE_UPDATED } from "@/lib/site";

// Only public, indexable pages. /demo is local only and /dashboard needs a sign-in.
export default function sitemap(): MetadataRoute.Sitemap {
  return [
    {
      url: SITE_URL,
      lastModified: new Date(SITE_UPDATED),
      changeFrequency: "weekly",
      priority: 1,
    },
    {
      url: `${SITE_URL}/docs`,
      lastModified: new Date(SITE_UPDATED),
      changeFrequency: "monthly",
      priority: 0.6,
    },
    // Every other docs page, from the same list that drives the docs nav.
    ...DOC_PAGES.filter(({ href }) => href !== "/docs").map(({ href }) => ({
      url: `${SITE_URL}${href}`,
      lastModified: new Date(SITE_UPDATED),
      changeFrequency: "monthly" as const,
      priority: 0.5,
    })),
  ];
}
