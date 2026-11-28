import Link from "next/link";
import { ArrowLeft, ArrowRight, Pencil } from "lucide-react";
import { cn } from "cn";
import { DOC_PAGES, DOC_SECTIONS, docPage, editUrl } from "../_lib/pages";
import { OnThisPage, type Toc } from "./on-this-page";

/** One docs page: title, body, an on-page contents list, a link to edit it, and links to the pages either side. */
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

        {page.edit !== false && (
          <p className="mt-14 text-sm">
            <a
              href={editUrl(href)}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/60"
            >
              <Pencil aria-hidden="true" className="size-3.5" />
              Edit this page on GitHub
              <span className="sr-only"> (opens in a new tab)</span>
            </a>
          </p>
        )}

        <nav
          aria-label="Previous and next page"
          className="mt-8 grid gap-4 border-t border-border pt-8 sm:grid-cols-2"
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
