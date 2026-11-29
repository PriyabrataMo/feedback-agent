import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import {
  Breadcrumbs,
  CARD_LINK,
  JsonLd,
  WaitlistBand,
} from "@/components/landing/content";
import {
  Markdown,
  outline,
  readingMinutes,
} from "@/components/landing/markdown";
import { post, POSTS } from "@/content/blog";
import {
  absolute,
  breadcrumbJsonLd,
  contentMetadata,
  longDate,
  ORGANIZATION,
} from "@/lib/content-seo";

type Props = { params: Promise<{ slug: string }> };

export function generateStaticParams() {
  return POSTS.map((p) => ({ slug: p.slug }));
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const p = post((await params).slug);
  if (!p) return {};
  return contentMetadata({
    path: `/blog/${p.slug}`,
    image: { url: `/blog/${p.slug}/og.png`, alt: `Title card: ${p.title}` },
    title: p.title,
    description: p.description,
    article: { published: p.published, modified: p.updated },
  });
}

export default async function BlogPost({ params }: Props) {
  const p = post((await params).slug);
  if (!p) notFound();
  const path = `/blog/${p.slug}`;
  const toc = outline(p.body);
  const more = POSTS.filter((o) => o.slug !== p.slug).slice(0, 2);

  return (
    <>
      <JsonLd
        data={{
          "@graph": [
            {
              "@type": "BlogPosting",
              "@id": absolute(`${path}#article`),
              headline: p.title,
              description: p.description,
              url: absolute(path),
              mainEntityOfPage: absolute(path),
              image: absolute(`${path}/og.png`),
              datePublished: p.published,
              dateModified: p.updated,
              inLanguage: "en",
              keywords: p.keywords.join(", "),
              wordCount: p.body.split(/\s+/).length,
              author: ORGANIZATION,
              publisher: ORGANIZATION,
              isPartOf: { "@id": absolute("/blog#blog") },
            },
            breadcrumbJsonLd([
              { name: "Blog", path: "/blog" },
              { name: p.title, path },
            ]),
          ],
        }}
      />
      <article className="mx-auto max-w-7xl px-5 pb-20 pt-10 sm:px-8 lg:pb-28">
        <Breadcrumbs
          crumbs={[
            { name: "Blog", path: "/blog" },
            { name: p.title, path },
          ]}
        />
        <header className="mt-10 max-w-4xl">
          <p className="font-mono text-xs text-sb-soft">
            <time dateTime={p.published}>{longDate(p.published)}</time>
            {p.updated !== p.published && (
              <>
                {" · Updated "}
                <time dateTime={p.updated}>{longDate(p.updated)}</time>
              </>
            )}
            {" · "}
            {readingMinutes(p.body)} min read · Showbug team
          </p>
          <h1 className="mt-5 font-display text-[clamp(2.25rem,4.5vw,3.75rem)] font-bold leading-[1.08] tracking-[-0.03em]">
            {p.title}
          </h1>
          <p className="mt-6 text-xl leading-relaxed text-sb-soft">
            {p.description}
          </p>
        </header>

        <div className="mt-14 gap-16 lg:grid lg:grid-cols-[minmax(0,1fr)_16rem]">
          <div className="max-w-3xl">
            <Markdown source={p.body} />
          </div>
          {toc.length > 0 && (
            <aside className="hidden lg:block">
              <nav aria-label="On this page" className="sticky top-28">
                <p className="sb-kicker">On this page</p>
                <ol className="mt-4 space-y-2.5 border-l border-sb-line text-sm">
                  {toc.map((h) => (
                    <li key={h.id}>
                      <a
                        href={`#${h.id}`}
                        className="-ml-px block border-l-2 border-transparent pl-4 text-sb-soft outline-none hover:border-sb-mark hover:text-sb-ink focus-visible:ring-3 focus-visible:ring-sb-focus/60"
                      >
                        {h.title}
                      </a>
                    </li>
                  ))}
                </ol>
              </nav>
            </aside>
          )}
        </div>

        <section aria-labelledby="more-heading" className="mt-20">
          <h2
            id="more-heading"
            className="font-display text-2xl font-bold tracking-tight"
          >
            More from the blog
          </h2>
          <ul className="mt-6 grid gap-5 md:grid-cols-2">
            {more.map((o) => (
              <li key={o.slug}>
                <Link href={`/blog/${o.slug}`} className={CARD_LINK}>
                  <span className="block font-display text-xl font-semibold leading-snug">
                    {o.title}
                  </span>
                  <span className="mt-2 block text-sm leading-relaxed text-sb-soft">
                    {o.description}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      </article>
      <WaitlistBand />
    </>
  );
}
