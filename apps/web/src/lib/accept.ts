/**
 * Whether a request's `Accept` header asks for Markdown rather than HTML. It must name `text/markdown` with a
 * quality above zero, rated at least as high as `text/html`: an agent that sends `text/markdown, text/html;q=0.9`
 * gets Markdown, while a browser (which lists html first and never names markdown) and a client that accepts any
 * type get HTML, as before.
 */
export function prefersMarkdown(accept: string | null): boolean {
  let markdown = -1;
  let html = -1;
  for (const part of (accept ?? "").toLowerCase().split(",")) {
    const [type, ...params] = part.split(";").map((p) => p.trim());
    const q = Number(
      params.find((p) => p.startsWith("q="))?.slice(2) ?? Number.NaN,
    );
    const quality = Number.isFinite(q) ? Math.min(Math.max(q, 0), 1) : 1;
    if (type === "text/markdown" || type === "text/x-markdown")
      markdown = Math.max(markdown, quality);
    else if (type === "text/html" || type === "application/xhtml+xml")
      html = Math.max(html, quality);
  }
  return markdown > 0 && markdown >= html;
}

/**
 * The docs page a request wants as Markdown, as the slug `/docs-md/<slug>` serves (`index` is the overview), or null
 * for any other request. `/docs/<slug>.md` always asks for it; `/docs` and `/docs/<slug>` ask for it only through
 * `Accept`.
 */
export function markdownSlug(
  pathname: string,
  accept: string | null,
): string | null {
  const match = /^\/docs(?:\/([a-z0-9-]+)(\.md)?)?\/?$/.exec(pathname);
  if (!match) return null;
  const [, slug, explicit] = match;
  if (!explicit && !prefersMarkdown(accept)) return null;
  return slug ?? "index";
}
