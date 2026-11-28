import type { SearchSection } from "./search";

/** More than this of one section is not needed to find it, and a long index is slow to ship. */
const MAX_TEXT = 8000;

const ENTITY: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: " ",
};

/** The characters an HTML escape stands for (React writes `&amp;`, `&lt;`, `&quot;`, `&#x27;`). */
export const decode = (html: string) =>
  html.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (whole, name: string) => {
    if (name[0] !== "#") return ENTITY[name.toLowerCase()] ?? whole;
    const code =
      name[1].toLowerCase() === "x"
        ? parseInt(name.slice(2), 16)
        : parseInt(name.slice(1), 10);
    return code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : whole;
  });

const BLOCKS =
  /<\/?(?:p|li|ul|ol|h[1-6]|pre|tr|td|th|div|section|article|header|footer|nav|br|blockquote|table|thead|tbody|dt|dd)\b[^>]*>/gi;

/** The words of some HTML: tags and the copy buttons gone, entities decoded, whitespace collapsed. */
export function plain(html: string): string {
  return decode(
    html
      .replace(/<!--[\s\S]*?-->/g, "")
      .replace(/<(script|style|button|svg)\b[\s\S]*?<\/\1>/gi, " ")
      .replace(BLOCKS, " ")
      .replace(/<[^>]*>/g, ""),
  )
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, MAX_TEXT);
}

/**
 * The searchable sections of a rendered docs page: the text before its first section, then each `<section id>` with the
 * title from its `<h2>`. Only the page's own article counts, not the navigation around it.
 */
export function sectionsOf(html: string): SearchSection[] {
  const article =
    /<article\b[^>]*>([\s\S]*?)<\/article>/i.exec(html)?.[1] ?? "";
  const body = article
    .replace(/<header\b[\s\S]*?<\/header>/i, "")
    .split(/<nav\b[^>]*aria-label="Previous and next page"/i)[0];
  const sections: SearchSection[] = [];
  const first = body.search(/<section\b/i);
  const intro = plain(first < 0 ? body : body.slice(0, first));
  if (intro) sections.push({ id: "", title: "", text: intro });
  for (const match of body.matchAll(
    /<section\b[^>]*\bid="([^"]+)"[^>]*>([\s\S]*?)<\/section>/gi,
  )) {
    const heading = /<h2\b[^>]*>([\s\S]*?)<\/h2>/i.exec(match[2]);
    sections.push({
      id: match[1],
      title: heading ? plain(heading[1]) : "",
      text: plain(heading ? match[2].replace(heading[0], "") : match[2]),
    });
  }
  return sections;
}
