import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import {
  Breadcrumbs,
  CARD_LINK,
  JsonLd,
  WaitlistBand,
} from "@/components/landing/content";
import { findUseCase, USE_CASES } from "@/content/use-cases";
import {
  absolute,
  breadcrumbJsonLd,
  contentMetadata,
  ORGANIZATION,
} from "@/lib/content-seo";

type Props = { params: Promise<{ slug: string }> };

export function generateStaticParams() {
  return USE_CASES.map((u) => ({ slug: u.slug }));
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const u = findUseCase((await params).slug);
  if (!u) return {};
  return contentMetadata({
    path: `/for/${u.slug}`,
    image: { url: `/for/${u.slug}/og.png`, alt: `Title card: ${u.h1}` },
    title: u.title,
    description: u.description,
  });
}

export default async function UseCasePage({ params }: Props) {
  const u = findUseCase((await params).slug);
  if (!u) notFound();
  const path = `/for/${u.slug}`;
  // /for has no page of its own, so the trail is Home › this page.
  const crumbs = [{ name: u.nav, path }];
  const others = USE_CASES.filter((o) => o.slug !== u.slug);

  return (
    <>
      <JsonLd
        data={{
          "@graph": [
            {
              "@type": "WebPage",
              "@id": absolute(path),
              name: u.title,
              description: u.description,
              url: absolute(path),
              inLanguage: "en",
              publisher: ORGANIZATION,
              about: {
                "@type": "SoftwareApplication",
                name: "Showbug",
                url: absolute(""),
                applicationCategory: "DeveloperApplication",
              },
            },
            {
              "@type": "FAQPage",
              "@id": absolute(`${path}#questions`),
              mainEntity: u.questions.map((q) => ({
                "@type": "Question",
                name: q.q,
                acceptedAnswer: { "@type": "Answer", text: q.a },
              })),
            },
            breadcrumbJsonLd(crumbs),
          ],
        }}
      />
      <div className="mx-auto max-w-7xl px-5 pt-10 sm:px-8">
        <Breadcrumbs crumbs={crumbs} />
        <header className="mt-10 max-w-4xl pb-16">
          <p className="sb-kicker">{u.kicker}</p>
          <h1 className="mt-3 font-display text-[clamp(2.5rem,5vw,4.25rem)] font-bold leading-[1.05] tracking-[-0.03em]">
            {u.h1}
          </h1>
          <p className="mt-6 text-lg leading-relaxed text-sb-soft sm:text-xl">
            {u.lead}
          </p>
          <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:flex-wrap">
            <Link
              href="/#waitlist"
              className="inline-flex min-h-12 items-center justify-center rounded-lg bg-sb-ink px-6 py-3 font-semibold whitespace-nowrap text-sb-paper outline-none transition-transform hover:-translate-y-0.5 focus-visible:ring-3 focus-visible:ring-sb-focus/60"
            >
              Join the waitlist
            </Link>
            <Link
              href="/#example-report"
              className="inline-flex min-h-12 items-center justify-center rounded-lg border border-sb-ink/30 bg-sb-surface px-6 py-3 font-semibold whitespace-nowrap outline-none hover:bg-sb-paper focus-visible:ring-3 focus-visible:ring-sb-focus/60"
            >
              See an example report
            </Link>
          </div>
        </header>
      </div>

      <section
        aria-labelledby="pain-heading"
        className="mx-auto max-w-7xl border-t border-sb-line px-5 py-16 sm:px-8"
      >
        <p className="sb-kicker">The problem</p>
        <h2
          id="pain-heading"
          className="mt-3 font-display text-3xl font-bold tracking-tight sm:text-4xl"
        >
          What it looks like today
        </h2>
        <ul className="mt-8 grid gap-5 md:grid-cols-3">
          {u.pains.map((p) => (
            <li
              key={p.title}
              className="rounded-xl border border-sb-line bg-sb-surface p-6"
            >
              <h3 className="font-display text-xl font-semibold">{p.title}</h3>
              <p className="mt-3 leading-relaxed text-sb-soft">{p.body}</p>
            </li>
          ))}
        </ul>
      </section>

      <section
        aria-labelledby="how-heading"
        className="border-y border-sb-line bg-sb-surface"
      >
        <div className="mx-auto max-w-7xl px-5 py-16 sm:px-8">
          <p className="sb-kicker">How it works</p>
          <h2
            id="how-heading"
            className="mt-3 font-display text-3xl font-bold tracking-tight sm:text-4xl"
          >
            How Showbug helps
          </h2>
          <ol className="mt-8 grid gap-5 md:grid-cols-3">
            {u.steps.map((s, i) => (
              <li
                key={s.title}
                className="rounded-xl border border-sb-line bg-sb-paper p-6"
              >
                <span className="font-mono text-xs text-sb-rec">
                  {String(i + 1).padStart(2, "0")}
                </span>
                <h3 className="mt-6 font-display text-xl font-semibold">
                  {s.title}
                </h3>
                <p className="mt-3 leading-relaxed text-sb-soft">{s.body}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <div className="mx-auto grid max-w-7xl gap-12 px-5 py-16 sm:px-8 lg:grid-cols-[1.3fr_0.7fr] lg:gap-20">
        <section id="questions" aria-labelledby="questions-heading">
          <h2
            id="questions-heading"
            className="font-display text-3xl font-bold tracking-tight sm:text-4xl"
          >
            Questions you will ask
          </h2>
          <dl className="mt-6 divide-y divide-sb-line border-y border-sb-line">
            {u.questions.map((q) => (
              <div key={q.q} className="py-5">
                <dt className="font-display text-lg font-semibold">{q.q}</dt>
                <dd className="mt-2 leading-relaxed text-sb-soft">{q.a}</dd>
              </div>
            ))}
          </dl>
        </section>
        <section aria-labelledby="limits-heading">
          <h2
            id="limits-heading"
            className="font-display text-3xl font-bold tracking-tight"
          >
            What does not fit yet
          </h2>
          <ul className="mt-6 list-disc space-y-3 pl-6 leading-relaxed text-sb-soft">
            {u.limits.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        </section>
      </div>

      <div className="mx-auto max-w-7xl px-5 pb-20 sm:px-8">
        <nav aria-labelledby="related-heading">
          <h2
            id="related-heading"
            className="font-display text-2xl font-bold tracking-tight"
          >
            Read next
          </h2>
          <ul className="mt-6 grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            {u.related.map((r) => (
              <li key={r.href}>
                <Link
                  href={r.href}
                  className={`${CARD_LINK} font-display text-lg font-semibold leading-snug`}
                >
                  {r.label}
                </Link>
              </li>
            ))}
          </ul>
          <p className="mt-8 text-sb-soft">
            Also built for:{" "}
            {others.map((o, i) => (
              <span key={o.slug}>
                {i > 0 && " · "}
                <Link
                  href={`/for/${o.slug}`}
                  className="font-medium text-sb-ink underline underline-offset-4"
                >
                  {o.nav}
                </Link>
              </span>
            ))}
          </p>
        </nav>
      </div>
      <WaitlistBand />
    </>
  );
}
