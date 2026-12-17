import Link from "next/link";
import type { Crumb } from "@/lib/content-seo";

export function JsonLd({ data }: { data: object }) {
  return (
    <script
      type="application/ld+json"
      dangerouslySetInnerHTML={{
        __html: JSON.stringify({
          "@context": "https://schema.org",
          ...data,
        }).replace(/</g, "\\u003c"),
      }}
    />
  );
}

/** Visible breadcrumbs, matching the BreadcrumbList in the page's JSON-LD. */
export function Breadcrumbs({ crumbs }: { crumbs: Crumb[] }) {
  const all = [{ name: "Home", path: "/" }, ...crumbs];
  return (
    <nav aria-label="Breadcrumb" className="font-mono text-xs text-sb-soft">
      <ol className="flex flex-wrap items-center gap-x-2 gap-y-1">
        {all.map((c, i) => (
          <li key={c.path} className="flex items-center gap-2">
            {i > 0 && <span aria-hidden="true">/</span>}
            {i === all.length - 1 ? (
              <span aria-current="page" className="text-sb-ink">
                {c.name}
              </span>
            ) : (
              <Link
                href={c.path}
                className="rounded-sm underline-offset-4 outline-none hover:text-sb-ink hover:underline focus-visible:ring-3 focus-visible:ring-sb-focus/60"
              >
                {c.name}
              </Link>
            )}
          </li>
        ))}
      </ol>
    </nav>
  );
}

/** The closing call to action on every content page. */
export function WaitlistBand({
  title = "Try Showbug with your own customers",
}: {
  title?: string;
}) {
  return (
    <section
      aria-labelledby="cta-heading"
      className="border-t border-sb-line bg-sb-surface"
    >
      <div className="mx-auto flex max-w-7xl flex-col gap-6 px-5 py-16 sm:px-8 lg:flex-row lg:items-center lg:justify-between">
        <div className="max-w-2xl">
          <h2
            id="cta-heading"
            className="font-display text-3xl font-bold tracking-tight sm:text-4xl"
          >
            {title}
          </h2>
          <p className="mt-3 leading-relaxed text-sb-soft">
            Showbug is in open beta and free to try. Sign in with Google and add
            one script tag, or read the docs to see exactly what a report
            contains.
          </p>
        </div>
        <div className="flex flex-col gap-3 sm:flex-row">
          <Link
            href="/login"
            className="inline-flex min-h-12 items-center justify-center rounded-lg bg-sb-ink px-6 py-3 font-semibold text-sb-paper outline-none transition-transform hover:-translate-y-0.5 focus-visible:ring-3 focus-visible:ring-sb-focus/60"
          >
            Start free
          </Link>
          <Link
            href="/docs"
            className="inline-flex min-h-12 items-center justify-center rounded-lg border border-sb-ink/30 bg-sb-paper px-6 py-3 font-semibold outline-none hover:bg-sb-surface focus-visible:ring-3 focus-visible:ring-sb-focus/60"
          >
            Read the docs
          </Link>
        </div>
      </div>
    </section>
  );
}

export const CARD_LINK =
  "group block h-full rounded-2xl border border-sb-line bg-sb-surface p-6 outline-none transition-colors hover:border-sb-ink/40 focus-visible:ring-3 focus-visible:ring-sb-focus/60";
