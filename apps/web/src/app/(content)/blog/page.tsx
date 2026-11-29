import Link from "next/link";
import {
  Breadcrumbs,
  CARD_LINK,
  JsonLd,
  WaitlistBand,
} from "@/components/landing/content";
import { readingMinutes } from "@/components/landing/markdown";
import { POSTS } from "@/content/blog";
import {
  absolute,
  breadcrumbJsonLd,
  contentMetadata,
  longDate,
  ORGANIZATION,
} from "@/lib/content-seo";

const TITLE = "Blog: better bug reports from customers";
const DESCRIPTION =
  "Practical guides on getting complete bug reports from customers: missing context, recordings and replays, Linear, privacy and the support-to-engineering handoff.";

export const metadata = contentMetadata({
  path: "/blog",
  title: TITLE,
  description: DESCRIPTION,
});

export default function BlogIndex() {
  return (
    <>
      <JsonLd
        data={{
          "@graph": [
            {
              "@type": "Blog",
              "@id": absolute("/blog#blog"),
              name: "Showbug blog",
              description: DESCRIPTION,
              url: absolute("/blog"),
              inLanguage: "en",
              publisher: ORGANIZATION,
              blogPost: POSTS.map((p) => ({
                "@type": "BlogPosting",
                headline: p.title,
                description: p.description,
                url: absolute(`/blog/${p.slug}`),
                datePublished: p.published,
                dateModified: p.updated,
              })),
            },
            breadcrumbJsonLd([{ name: "Blog", path: "/blog" }]),
          ],
        }}
      />
      <div className="mx-auto max-w-7xl px-5 pb-20 pt-10 sm:px-8 lg:pb-28">
        <Breadcrumbs crumbs={[{ name: "Blog", path: "/blog" }]} />
        <header className="mt-10 max-w-3xl">
          <p className="sb-kicker">Blog</p>
          <h1 className="mt-3 font-display text-[clamp(2.5rem,5vw,4rem)] font-bold leading-[1.05] tracking-[-0.03em]">
            Better bug reports from customers
          </h1>
          <p className="mt-6 text-lg leading-relaxed text-sb-soft sm:text-xl">
            Practical guides for product, support and engineering teams on
            getting bug reports they can act on, and keeping customers in the
            loop.
          </p>
        </header>
        <ul className="mt-14 grid gap-5 md:grid-cols-2">
          {POSTS.map((p) => (
            <li key={p.slug}>
              <Link href={`/blog/${p.slug}`} className={CARD_LINK}>
                <p className="font-mono text-xs text-sb-soft">
                  <time dateTime={p.published}>{longDate(p.published)}</time>
                  {" · "}
                  {readingMinutes(p.body)} min read
                </p>
                <h2 className="mt-4 font-display text-2xl font-semibold leading-snug group-hover:underline group-hover:decoration-sb-mark group-hover:decoration-2 group-hover:underline-offset-4">
                  {p.title}
                </h2>
                <p className="mt-3 leading-relaxed text-sb-soft">
                  {p.description}
                </p>
              </Link>
            </li>
          ))}
        </ul>
      </div>
      <WaitlistBand />
    </>
  );
}
