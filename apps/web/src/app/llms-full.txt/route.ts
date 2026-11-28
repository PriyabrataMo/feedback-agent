import { docsContext } from "@/app/docs/_lib/markdown-context";
import { renderAllDocs } from "@/app/docs/_lib/markdown-pages";

/**
 * /llms-full.txt (llmstxt.org): every docs page as Markdown in one file, so an agent can read or search the whole
 * documentation in one request. Each page starts at a `<!-- page: <path> -->` line; the API's `search_docs` and
 * `get_doc` tools split on it. Built per request, so each environment links to its own origins.
 */
export async function GET() {
  const body = await renderAllDocs(await docsContext());
  return new Response(body, {
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "public, max-age=300",
    },
  });
}
