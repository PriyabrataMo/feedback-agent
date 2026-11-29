import { cacheLife } from "next/cache";
import { DocPage } from "../_components/doc-page";
import { A, C, Callout, Section } from "../_components/prose";
import { Markdown } from "../_lib/markdown";
import { docMetadata } from "../_lib/pages";

export const metadata = docMetadata("/docs/changelog");

const REPO = "PriyabrataMo/feedback-agent";
const RELEASES_PAGE = `https://github.com/${REPO}/releases`;

type Release = {
  tag: string;
  name: string;
  url: string;
  date: string | null;
  prerelease: boolean;
  body: string;
};

const safeUrl = (url: string) =>
  url.startsWith("https://github.com/") ? url : null;

const text = (v: unknown) => (typeof v === "string" ? v : "");

/** A release-please body starts with its own "## [1.2.3](compare) (date)" line, which the header already shows. */
const withoutTitle = (body: string, tag: string) =>
  body.replace(
    new RegExp(
      `^\\s*#{1,6}\\s*\\[?v?${tag.replace(/^v/, "").replace(/\./g, "\\.")}\\b.*\\n`,
    ),
    "",
  );

/** GitHub's published releases, newest first, or null when GitHub did not answer. Cached for an hour, a failure for minutes. */
async function releases(): Promise<Release[] | null> {
  "use cache";
  try {
    const res = await fetch(
      `https://api.github.com/repos/${REPO}/releases?per_page=30`,
      {
        headers: {
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
        },
        signal: AbortSignal.timeout(5000),
      },
    );
    const data: unknown = res.ok ? await res.json() : null;
    if (!Array.isArray(data)) {
      cacheLife("minutes");
      return null;
    }
    cacheLife("hours");
    return data
      .filter((r) => r && !r.draft && text(r.tag_name))
      .map((r) => ({
        tag: text(r.tag_name),
        name: text(r.name) || text(r.tag_name),
        url: safeUrl(text(r.html_url)) ?? RELEASES_PAGE,
        date: text(r.published_at) || null,
        prerelease: r.prerelease === true,
        body: withoutTitle(text(r.body), text(r.tag_name)),
      }));
  } catch {
    cacheLife("minutes");
    return null;
  }
}

const day = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "long",
  year: "numeric",
  timeZone: "UTC",
});

const anchor = (tag: string) => `release-${tag.replace(/[^\w.-]/g, "-")}`;

export default async function ChangelogPage() {
  const list = await releases();
  const toc = (list ?? [])
    .slice(0, 12)
    .map((r) => [anchor(r.tag), r.name] as const);

  return (
    <DocPage href="/docs/changelog" toc={toc}>
      {list === null ? (
        <Callout title="The release notes could not be loaded">
          <p>
            GitHub did not answer just now. Read them on{" "}
            <A href={RELEASES_PAGE}>GitHub Releases</A>.
          </p>
        </Callout>
      ) : list.length === 0 ? (
        <p>
          No releases yet. They will appear here, and on{" "}
          <A href={RELEASES_PAGE}>GitHub Releases</A>.
        </p>
      ) : (
        <>
          <p>
            Every release, newest first, from{" "}
            <A href={RELEASES_PAGE}>GitHub Releases</A>.
          </p>
          {list.map((r) => (
            <Section key={r.tag} id={anchor(r.tag)} title={r.name}>
              <p className="text-sm text-muted-foreground">
                {r.name !== r.tag && (
                  <>
                    <C>{r.tag}</C> ·{" "}
                  </>
                )}
                {r.date && <>{day.format(new Date(r.date))} · </>}
                {r.prerelease && <>Pre-release · </>}
                <A href={r.url}>On GitHub</A>
              </p>
              {r.body.trim() ? (
                <Markdown source={r.body} />
              ) : (
                <p className="text-muted-foreground">No notes.</p>
              )}
            </Section>
          ))}
        </>
      )}
    </DocPage>
  );
}
