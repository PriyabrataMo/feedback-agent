import Link from "next/link";
import {
  Breadcrumbs,
  CARD_LINK,
  JsonLd,
  WaitlistBand,
} from "@/components/landing/content";
import { COMPARISONS } from "@/content/compare";
import {
  absolute,
  breadcrumbJsonLd,
  contentMetadata,
  longDate,
  ORGANIZATION,
} from "@/lib/content-seo";

const TITLE = "Showbug compared with Jam, BugHerd, Marker.io and Usersnap";
const DESCRIPTION =
  "Fair, sourced comparisons of Showbug with Jam, BugHerd, Marker.io and Usersnap: who files the report, what is captured, integrations, hosting and pricing.";

export const metadata = contentMetadata({
  path: "/compare",
  title: TITLE,
  description: DESCRIPTION,
});

export default function CompareIndex() {
  return (
    <>
      <JsonLd
        data={{
          "@graph": [
            {
              "@type": "CollectionPage",
              "@id": absolute("/compare"),
              name: TITLE,
              description: DESCRIPTION,
              url: absolute("/compare"),
              inLanguage: "en",
              publisher: ORGANIZATION,
              mainEntity: {
                "@type": "ItemList",
                itemListElement: COMPARISONS.map((c, i) => ({
                  "@type": "ListItem",
                  position: i + 1,
                  name: `Showbug vs ${c.name}`,
                  url: absolute(`/compare/${c.slug}`),
                })),
              },
            },
            breadcrumbJsonLd([{ name: "Compare", path: "/compare" }]),
          ],
        }}
      />
      <div className="mx-auto max-w-7xl px-5 pb-20 pt-10 sm:px-8 lg:pb-28">
        <Breadcrumbs crumbs={[{ name: "Compare", path: "/compare" }]} />
        <header className="mt-10 max-w-3xl">
          <p className="sb-kicker">Compare</p>
          <h1 className="mt-3 font-display text-[clamp(2.5rem,5vw,4rem)] font-bold leading-[1.05] tracking-[-0.03em]">
            How Showbug compares
          </h1>
          <p className="mt-6 text-lg leading-relaxed text-sb-soft sm:text-xl">
            Most bug reporting tools are built for your own team, or for clients
            reviewing a website. Showbug is built for your customers, inside
            your SaaS app, and asks them follow-up questions out loud. These
            pages say where each tool fits, including where the others are
            ahead.
          </p>
        </header>
        <ul className="mt-14 grid gap-5 md:grid-cols-2">
          {COMPARISONS.map((c) => (
            <li key={c.slug}>
              <Link href={`/compare/${c.slug}`} className={CARD_LINK}>
                <span className="block font-display text-2xl font-semibold group-hover:underline group-hover:decoration-sb-mark group-hover:decoration-2 group-hover:underline-offset-4">
                  Showbug vs {c.name}
                </span>
                <span className="mt-3 block leading-relaxed text-sb-soft">
                  {c.summary}
                </span>
                <span className="mt-4 block font-mono text-xs text-sb-soft">
                  Last checked {longDate(c.checked)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
        <section
          aria-labelledby="method-heading"
          className="mt-16 max-w-3xl rounded-2xl border border-sb-line bg-sb-surface p-6 sm:p-8"
        >
          <h2
            id="method-heading"
            className="font-display text-2xl font-bold tracking-tight"
          >
            How these comparisons are written
          </h2>
          <ul className="mt-4 list-disc space-y-2 pl-6 leading-relaxed text-sb-soft">
            <li>
              Claims about other products come only from their own public pages,
              linked at the bottom of each comparison.
            </li>
            <li>Each page shows the date it was last checked.</li>
            <li>
              Each page lists where the other product is ahead and where Showbug
              is behind: no Jira, desktop Chrome only, no mobile and no public
              pricing yet.
            </li>
          </ul>
        </section>
      </div>
      <WaitlistBand />
    </>
  );
}
