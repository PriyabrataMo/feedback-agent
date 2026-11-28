/** The docs search: pure functions over an index of the pages' text. The index is built by `search-index/route.ts`. */

export type SearchSection = {
  /** The section's anchor on its page; empty for the text before the first section. */
  id: string;
  title: string;
  text: string;
};

export type SearchPage = {
  href: string;
  title: string;
  description: string;
  sections: SearchSection[];
};

export type Hit = {
  /** The page, with `#section` when the match is inside one. */
  href: string;
  page: string;
  section: string | null;
  excerpt: string;
};

/** What the reader typed, as lower-case terms. Every term must match, so more words narrow the result. */
export const termsOf = (query: string) =>
  query.toLowerCase().split(/\s+/).filter(Boolean);

function occurrences(text: string, term: string, cap: number): number {
  let count = 0;
  for (
    let at = text.indexOf(term);
    at >= 0 && count < cap;
    at = text.indexOf(term, at + term.length)
  )
    count++;
  return count;
}

/** How well a title and a body match every term, or null when one term is missing from both. */
function score(terms: string[], title: string, body: string): number | null {
  const t = title.toLowerCase();
  const b = body.toLowerCase();
  let total = 0;
  for (const term of terms) {
    const inTitle = t.includes(term);
    const count = occurrences(b, term, 3);
    if (!inTitle && count === 0) return null;
    total += (inTitle ? 8 : 0) + count;
  }
  if (terms.length > 1 && `${t} ${b}`.includes(terms.join(" "))) total += 6;
  return total;
}

/** About 170 characters of `text` around the first term in it, cut at word edges. */
export function excerpt(text: string, terms: string[]): string {
  const lower = text.toLowerCase();
  const found = terms.map((term) => lower.indexOf(term)).filter((i) => i >= 0);
  const at = found.length ? Math.min(...found) : 0;
  let start = Math.max(0, at - 50);
  if (start > 0) {
    const space = text.indexOf(" ", start);
    if (space >= 0 && space < at) start = space + 1;
  }
  let end = Math.min(text.length, start + 170);
  if (end < text.length) {
    const space = text.lastIndexOf(" ", end);
    if (space > at) end = space;
  }
  return `${start > 0 ? "…" : ""}${text.slice(start, end).trim()}${end < text.length ? "…" : ""}`;
}

const MAX_PER_PAGE = 3;

/** The best matches for a query: pages by title and summary, then sections by title and text. */
export function search(index: SearchPage[], query: string, limit = 8): Hit[] {
  const terms = termsOf(query);
  if (!terms.length) return [];
  const found: { hit: Hit; score: number; order: number }[] = [];
  for (const page of index) {
    const pageScore = score(terms, page.title, page.description);
    if (pageScore !== null)
      found.push({
        hit: {
          href: page.href,
          page: page.title,
          section: null,
          excerpt: page.description,
        },
        score: pageScore + 10, // a page's own name is the strongest thing to match
        order: found.length,
      });
    for (const section of page.sections) {
      const s = score(terms, section.title, section.text);
      if (s === null) continue;
      found.push({
        hit: {
          href: section.id ? `${page.href}#${section.id}` : page.href,
          page: page.title,
          section: section.title || null,
          excerpt: excerpt(section.text, terms),
        },
        score: s,
        order: found.length,
      });
    }
  }
  found.sort((a, b) => b.score - a.score || a.order - b.order);
  const perPage = new Map<string, number>();
  const hits: Hit[] = [];
  for (const { hit } of found) {
    const page = hit.href.split("#")[0];
    const used = perPage.get(page) ?? 0;
    if (used >= MAX_PER_PAGE) continue;
    perPage.set(page, used + 1);
    hits.push(hit);
    if (hits.length === limit) break;
  }
  return hits;
}

/** `text` cut into pieces, each saying whether it is one of the terms: for marking a match in a result. */
export function highlight(
  text: string,
  terms: string[],
): { text: string; match: boolean }[] {
  if (!terms.length) return [{ text, match: false }];
  const pattern = terms
    .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
    .sort((a, b) => b.length - a.length)
    .join("|");
  return text
    .split(new RegExp(`(${pattern})`, "gi"))
    .filter(Boolean)
    .map((piece) => ({
      text: piece,
      match: terms.includes(piece.toLowerCase()),
    }));
}
