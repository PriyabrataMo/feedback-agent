import type { Metadata } from "next";
import { CANONICAL_URL, SITE_NAME } from "@/lib/site";

/** Canonical, Open Graph and Twitter tags for one blog, comparison or use-case page. */
export function contentMetadata({
  path,
  title,
  description,
  image,
  article,
}: {
  path: string;
  title: string;
  description: string;
  /** A 1200×630 card from an og.png route; without one the site image is used. */
  image?: { url: string; alt: string };
  article?: { published: string; modified: string };
}): Metadata {
  const images = image && [{ ...image, width: 1200, height: 630 }];
  const social = { title: `${title} · ${SITE_NAME}`, description, images };
  return {
    title,
    description,
    alternates: { canonical: path },
    openGraph: {
      ...social,
      url: path,
      ...(article
        ? {
            type: "article",
            publishedTime: article.published,
            modifiedTime: article.modified,
          }
        : { type: "website" }),
    },
    twitter: { ...social, card: "summary_large_image" },
  };
}

export const ORGANIZATION = {
  "@type": "Organization",
  "@id": `${CANONICAL_URL}/#organization`,
  name: SITE_NAME,
  url: CANONICAL_URL,
  logo: `${CANONICAL_URL}/icon.svg`,
};

export type Crumb = { name: string; path: string };

export function breadcrumbJsonLd(crumbs: Crumb[]) {
  return {
    "@type": "BreadcrumbList",
    itemListElement: [{ name: SITE_NAME, path: "" }, ...crumbs].map((c, i) => ({
      "@type": "ListItem",
      position: i + 1,
      name: c.name,
      item: `${CANONICAL_URL}${c.path}`,
    })),
  };
}

export const absolute = (path: string) => `${CANONICAL_URL}${path}`;

/** 2026-11-29 → 29 November 2026, the same on server and client. */
export const longDate = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
