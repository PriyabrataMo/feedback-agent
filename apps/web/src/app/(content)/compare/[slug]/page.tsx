import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import {
  Breadcrumbs,
  CARD_LINK,
  JsonLd,
  WaitlistBand,
} from "@/components/landing/content";
import { comparison, COMPARISONS } from "@/content/compare";
import {
  absolute,
  breadcrumbJsonLd,
  contentMetadata,
  longDate,
  ORGANIZATION,
} from "@/lib/content-seo";

type Props = { params: Promise<{ slug: string }> };

export function generateStaticParams() {
  return COMPARISONS.map((c) => ({ slug: c.slug }));
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const c = comparison((await params).slug);
  if (!c) return {};
  return contentMetadata({
    path: `/compare/${c.slug}`,
    image: {
      url: `/compare/${c.slug}/og.png`,
      alt: `Title card: Showbug vs ${c.name}`,
    },
    title: `Showbug vs ${c.name}: a ${c.name} alternative for customer bug reports`,
    description: c.description,
  });
}

export default async function ComparePage({ params }: Props) {
  const c = comparison((await params).slug);
  if (!c) notFound();
  const path = `/compare/${c.slug}`;
  const crumbs = [
    { name: "Compare", path: "/compare" },
    { name: `Showbug vs ${c.name}`, path },
  ];
  const others = COMPARISONS.filter((o) => o.slug !== c.slug);

  return (
    <>
      <JsonLd
        data={{
          "@graph": [
            {
              "@type": "WebPage",
              "@id": absolute(path),
              name: `Showbug vs ${c.name}`,
              description: c.description,
              url: absolute(path),
              inLanguage: "en",
              dateModified: c.checked,
              publisher: ORGANIZATION,
              about: [
                {
                  "@type": "SoftwareApplication",
                  name: "Showbug",
                  url: absolute(""),
                },
                { "@type": "SoftwareApplication", name: c.name, url: c.site },
              ],
              citation: c.sources.map((s) => s.url),
            },
            breadcrumbJsonLd(crumbs),
          ],
        }}
      />
      <div className="mx-auto max-w-7xl px-5 pb-20 pt-10 sm:px-8 lg:pb-28">
        <Breadcrumbs crumbs={crumbs} />
        <header className="mt-10 max-w-4xl">
          <p className="sb-kicker">Comparison</p>
          <h1 className="mt-3 font-display text-[clamp(2.5rem,5vw,4.25rem)] font-bold leading-[1.05] tracking-[-0.03em]">
            Showbug vs {c.name}
          </h1>
          <p className="mt-6 text-lg leading-relaxed text-sb-soft sm:text-xl">
            {c.summary} Showbug is a voice bug reporting widget: your customers
            explain a problem out loud inside your app, and your team gets one
            report with the recording, replay and logs.
          </p>
          <p className="mt-6 inline-flex flex-wrap items-center gap-2 rounded-full border border-sb-line bg-sb-surface px-3 py-1.5 font-mono text-xs text-sb-soft">
            <span className="size-2 rounded-full bg-sb-mark" />
            Last checked{" "}
            <time dateTime={c.checked} className="text-sb-ink">
              {longDate(c.checked)}
            </time>{" "}
            against {c.name}’s public pages (
            <a href="#sources" className="underline underline-offset-2">
              sources
            </a>
            )
          </p>
        </header>

        <section aria-labelledby="fit-heading" className="mt-16">
          <h2
            id="fit-heading"
            className="font-display text-3xl font-bold tracking-tight"
          >
            Which one fits
          </h2>
          <div className="mt-6 grid gap-5 md:grid-cols-2">
            <FitCard title={`Choose ${c.name} if`} items={c.chooseThem} />
            <FitCard
              title="Choose Showbug if"
              items={c.chooseShowbug}
              highlight
            />
          </div>
        </section>

        <section aria-labelledby="table-heading" className="mt-16">
          <h2
            id="table-heading"
            className="font-display text-3xl font-bold tracking-tight"
          >
            Side by side
          </h2>
          <div
            role="region"
            aria-labelledby="table-heading"
            tabIndex={0}
            className="mt-6 overflow-x-auto rounded-2xl border border-sb-line bg-sb-surface outline-none focus-visible:ring-3 focus-visible:ring-sb-focus/60"
          >
            <table className="w-full min-w-[44rem] border-collapse text-left text-sm leading-relaxed">
              <caption className="sr-only">
                Showbug compared with {c.name}, as stated on each product’s own
                pages
              </caption>
              <thead>
                <tr className="border-b border-sb-line font-mono text-xs uppercase tracking-wider text-sb-soft">
                  <th scope="col" className="w-44 px-5 py-4 font-medium">
                    <span className="sr-only">Aspect</span>
                  </th>
                  <th scope="col" className="px-5 py-4 font-medium">
                    {c.name}
                  </th>
                  <th scope="col" className="px-5 py-4 font-medium text-sb-ink">
                    Showbug
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-sb-line">
                {c.rows.map(([aspect, them, us]) => (
                  <tr key={aspect} className="align-top">
                    <th
                      scope="row"
                      className="px-5 py-4 font-display text-base font-semibold"
                    >
                      {aspect}
                    </th>
                    <td className="px-5 py-4 text-sb-soft">{them}</td>
                    <td className="px-5 py-4">{us}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <div className="mt-16 grid gap-12 lg:grid-cols-2">
          <section aria-labelledby="lead-heading">
            <h2
              id="lead-heading"
              className="font-display text-3xl font-bold tracking-tight"
            >
              Where {c.name} is ahead today
            </h2>
            <ul className="mt-6 list-disc space-y-2 pl-6 text-lg leading-relaxed text-sb-soft">
              {c.theyLead.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </section>
          <section aria-labelledby="limits-heading">
            <h2
              id="limits-heading"
              className="font-display text-3xl font-bold tracking-tight"
            >
              Showbug’s limits, plainly
            </h2>
            <ul className="mt-6 list-disc space-y-2 pl-6 text-lg leading-relaxed text-sb-soft">
              <li>No Jira integration yet.</li>
              <li>
                Desktop Chrome only; Edge is untested; no Safari, Firefox or
                mobile.
              </li>
              <li>Pre-launch: access by invitation, and no public pricing.</li>
              <li>
                Recordings are stored in one region (Mumbai) for 30 days, with
                no choice of region yet.
              </li>
            </ul>
          </section>
        </div>

        <section
          id="sources"
          aria-labelledby="sources-heading"
          className="mt-16 scroll-mt-28 rounded-2xl border border-sb-line bg-sb-surface p-6 sm:p-8"
        >
          <h2
            id="sources-heading"
            className="font-display text-2xl font-bold tracking-tight"
          >
            Sources
          </h2>
          <p className="mt-3 max-w-3xl leading-relaxed text-sb-soft">
            Everything said about {c.name} on this page comes from its own
            public pages, read on{" "}
            <time dateTime={c.checked}>{longDate(c.checked)}</time>. Prices and
            features change, so check them before you decide. Showbug’s side
            comes from our{" "}
            <Link href="/docs" className="underline underline-offset-2">
              docs
            </Link>
            .
          </p>
          <ul className="mt-5 grid gap-x-8 gap-y-2 sm:grid-cols-2">
            {c.sources.map((s) => (
              <li key={s.url}>
                <a
                  href={s.url}
                  rel="noopener"
                  className="font-medium underline decoration-sb-mark decoration-2 underline-offset-4 [overflow-wrap:anywhere] hover:decoration-sb-ink"
                >
                  {s.label}
                </a>
              </li>
            ))}
          </ul>
        </section>

        <nav aria-labelledby="others-heading" className="mt-16">
          <h2
            id="others-heading"
            className="font-display text-2xl font-bold tracking-tight"
          >
            Other comparisons
          </h2>
          <ul className="mt-6 grid gap-5 md:grid-cols-3">
            {others.map((o) => (
              <li key={o.slug}>
                <Link href={`/compare/${o.slug}`} className={CARD_LINK}>
                  <span className="block font-display text-xl font-semibold">
                    Showbug vs {o.name}
                  </span>
                  <span className="mt-2 block text-sm leading-relaxed text-sb-soft">
                    {o.summary}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </div>
      <WaitlistBand />
    </>
  );
}

function FitCard({
  title,
  items,
  highlight,
}: {
  title: string;
  items: string[];
  highlight?: boolean;
}) {
  return (
    <div
      className={`rounded-2xl border p-6 ${highlight ? "border-sb-mark/60 bg-sb-mark/10" : "border-sb-line bg-sb-surface"}`}
    >
      <h3 className="font-display text-xl font-semibold">{title}</h3>
      <ul className="mt-4 list-disc space-y-2 pl-5 leading-relaxed text-sb-soft">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}
