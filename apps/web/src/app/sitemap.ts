import type { MetadataRoute } from "next";
import { DOC_PAGES } from "@/app/docs/_lib/pages";
import { POSTS } from "@/content/blog";
import { COMPARISONS } from "@/content/compare";
import { USE_CASES } from "@/content/use-cases";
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
    ...USE_CASES.map(({ slug }) => ({
      url: `${SITE_URL}/for/${slug}`,
      lastModified: new Date(SITE_UPDATED),
      changeFrequency: "monthly" as const,
      priority: 0.8,
    })),
    {
      url: `${SITE_URL}/blog`,
      lastModified: new Date(POSTS[0].updated),
      changeFrequency: "weekly",
      priority: 0.7,
    },
    ...POSTS.map(({ slug, updated }) => ({
      url: `${SITE_URL}/blog/${slug}`,
      lastModified: new Date(updated),
      changeFrequency: "monthly" as const,
      priority: 0.6,
    })),
    {
      url: `${SITE_URL}/compare`,
      lastModified: new Date(SITE_UPDATED),
      changeFrequency: "monthly",
      priority: 0.6,
    },
    // lastmod is the day each comparison was last checked against the vendor's pages.
    ...COMPARISONS.map(({ slug, checked }) => ({
      url: `${SITE_URL}/compare/${slug}`,
      lastModified: new Date(checked),
      changeFrequency: "monthly" as const,
      priority: 0.6,
    })),
  ];
}
