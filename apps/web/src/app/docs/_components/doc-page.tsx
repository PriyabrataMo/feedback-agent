import Link from "next/link";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { cn } from "@/lib/cn";
import { CANONICAL_URL, SITE_NAME } from "@/lib/site";
import { DOC_PAGES, DOC_SECTIONS, docPage } from "../_lib/pages";
import { OnThisPage, type Toc } from "./on-this-page";

/** One docs page: title, body, an on-page contents list and links to the pages either side. */
export function DocPage({
  href,
  toc,
  children,
}: {
  href: string;
  toc: Toc;
  children: React.ReactNode;
}) {
  const page = docPage(href);
  const i = DOC_PAGES.indexOf(page);
  const prev = DOC_PAGES[i - 1];
  const next = DOC_PAGES[i + 1];
  const section = DOC_SECTIONS.find((s) => s.pages.includes(page))?.title;

  return (
    <div className="flex gap-12">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(docJsonLd(page)).replace(/</g, "\\u003c"),
        }}
      />
      <article className="min-w-0 max-w-3xl flex-1">
        <header className="mb-10 space-y-3 border-b border-border pb-8">
          <p className="text-sm font-semibold text-primary">{section}</p>
          <h1 className="font-display text-3xl font-bold tracking-tight md:text-4xl">
            {page.title}
          </h1>
          <p className="text-lg leading-8 text-muted-foreground">
            {page.description}
          </p>
        </header>

        <div className="space-y-12 text-base leading-7">{children}</div>

        <nav
          aria-label="Previous and next page"
          className="mt-16 grid gap-4 border-t border-border pt-8 sm:grid-cols-2"
        >
          {prev ? <PageLink page={prev} dir="prev" /> : <span />}
          {next && <PageLink page={next} dir="next" />}
        </nav>
      </article>

      {toc.length > 0 && (
        <aside className="hidden w-56 shrink-0 xl:block">
          <div className="sticky top-24">
            <OnThisPage items={toc} />
          </div>
        </aside>
      )}
    </div>
  );
}

function PageLink({
  page,
  dir,
}: {
  page: { href: string; title: string };
  dir: "prev" | "next";
}) {
  return (
    <Link
      href={page.href}
      rel={dir}
      className={cn(
        "group rounded-md border border-border p-4 outline-none hover:border-primary focus-visible:ring-3 focus-visible:ring-ring/60",
        dir === "next" && "text-right sm:col-start-2",
      )}
    >
      <span
        className={cn(
          "flex items-center gap-1 text-sm text-muted-foreground group-hover:text-primary",
          dir === "next" && "justify-end",
        )}
      >
        {dir === "prev" && <ArrowLeft aria-hidden="true" className="size-4" />}
        {dir === "prev" ? "Previous" : "Next"}
        {dir === "next" && <ArrowRight aria-hidden="true" className="size-4" />}
      </span>
      <span className="mt-1 block font-semibold">{page.title}</span>
    </Link>
  );
}

/** TechArticle + BreadcrumbList (Home › Docs › page) for search engines. */
function docJsonLd(page: { href: string; title: string; description: string }) {
  const url = `${CANONICAL_URL}${page.href}`;
  const crumbs = [
    { name: SITE_NAME, url: CANONICAL_URL },
    { name: "Docs", url: `${CANONICAL_URL}/docs` },
    ...(page.href === "/docs" ? [] : [{ name: page.title, url }]),
  ];
  return {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "TechArticle",
        headline: page.title,
        description: page.description,
        url,
        inLanguage: "en",
        publisher: {
          "@type": "Organization",
          name: SITE_NAME,
          url: CANONICAL_URL,
        },
      },
      {
        "@type": "BreadcrumbList",
        itemListElement: crumbs.map((c, i) => ({
          "@type": "ListItem",
          position: i + 1,
          name: c.name,
          item: c.url,
        })),
      },
    ],
  };
}
