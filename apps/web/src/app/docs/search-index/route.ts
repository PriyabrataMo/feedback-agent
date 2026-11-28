import { DOC_PAGES } from "../_lib/pages";
import type { SearchPage } from "../_lib/search";
import { sectionsOf } from "../_lib/search-html";

const FRESH = 10 * 60_000;
// A page that did not answer (a cold dev server) is listed by its title only; ask again sooner.
const RETRY = 30_000;

type Index = { until: number; complete: boolean; pages: SearchPage[] };

let cached: Index | null = null;
let building: Promise<Index> | null = null;

/**
 * Asks this server for every docs page and keeps the text of each section, so the index holds what a reader sees,
 * including the pages that render per request. The request goes to the server's own port, with the visitor's host
 * passed on so the pages show this environment's addresses.
 */
async function build(headers: Headers): Promise<Index> {
  const origin = `http://127.0.0.1:${process.env.PORT ?? "3000"}`;
  const forwarded: Record<string, string> = {};
  const host = headers.get("x-forwarded-host") ?? headers.get("host");
  if (host) forwarded["x-forwarded-host"] = host;
  const proto = headers.get("x-forwarded-proto");
  if (proto) forwarded["x-forwarded-proto"] = proto;

  let complete = true;
  const pages = await Promise.all(
    DOC_PAGES.map(async ({ href, title, description }): Promise<SearchPage> => {
      try {
        const response = await fetch(`${origin}${href}`, {
          headers: { accept: "text/html", ...forwarded },
          signal: AbortSignal.timeout(20_000),
        });
        if (!response.ok) throw new Error(`${href}: ${response.status}`);
        return {
          href,
          title,
          description,
          sections: sectionsOf(await response.text()),
        };
      } catch {
        complete = false;
        return { href, title, description, sections: [] };
      }
    }),
  );
  return (cached = {
    until: Date.now() + (complete ? FRESH : RETRY),
    complete,
    pages,
  });
}

/** The docs search index, for the search box in the docs header. */
export async function GET(request: Request) {
  let index: Index;
  if (cached && cached.until > Date.now()) index = cached;
  else {
    building ??= build(request.headers).finally(() => {
      building = null;
    });
    index = await building;
  }
  return Response.json(
    { pages: index.pages },
    {
      headers: {
        "Cache-Control": index.complete ? "public, max-age=300" : "no-store",
      },
    },
  );
}
