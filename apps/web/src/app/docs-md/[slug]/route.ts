import { docsContext } from "@/app/docs/_lib/markdown-context";
import { renderDoc } from "@/app/docs/_lib/markdown-pages";

/**
 * One docs page as Markdown. Nobody links here: `src/proxy.ts` rewrites `/docs/<slug>.md`, and `/docs/<slug>` when the
 * request's `Accept` prefers Markdown, to this route (`index` is the overview at `/docs`). The page is the HTML page's
 * own content (app/docs/_lib/markdown.ts), with this environment's origins filled in, so it is built per request.
 */
export async function GET(
  _request: Request,
  { params }: { params: Promise<{ slug: string }> },
) {
  const { slug } = await params;
  const ctx = await docsContext();
  const markdown = /^[a-z0-9-]+$/.test(slug)
    ? await renderDoc(slug === "index" ? "/docs" : `/docs/${slug}`, ctx)
    : null;
  if (markdown === null)
    return new Response("Not found\n", {
      status: 404,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  return new Response(markdown, {
    headers: {
      "Content-Type": "text/markdown; charset=utf-8",
      "Cache-Control": "public, max-age=300",
      // The same address answers HTML to a browser and this to an agent that asks for Markdown.
      Vary: "Accept",
    },
  });
}
