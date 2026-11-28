import { CodeBlock } from "@/components/app/copy";
import { snippets, type SnippetTab } from "@/lib/snippets";
import { docsContext } from "../_lib/markdown-context";

export const KEY_PLACEHOLDER = "pk_your_project_key";

export type SnippetKind = SnippetTab | "csp";

/** What an install snippet says for these origins: shown by the page, and written out by its Markdown twin. */
export function snippetCode(
  kind: SnippetKind,
  origin: string,
  api: string,
): string {
  if (kind === "csp")
    return `script-src   ${origin}
connect-src  ${api}
             https://*.s3.ap-south-1.amazonaws.com
style-src   'unsafe-inline'`;
  return snippets(`${origin}/sdk/loader.js`, api, KEY_PLACEHOLDER)[kind];
}

/**
 * Install code with this environment's loader and API origins filled in. Only a request knows them, so the code is
 * written into the page's own HTML, not behind a Suspense fallback: a reader that runs no JavaScript (a crawler, an
 * agent, `curl`) would be left with the fallback. A page that shows a snippet therefore renders per request and must
 * export `instant = false` (a blocking route); the pages without one stay static.
 */
export async function Snippet({ kind }: { kind: SnippetKind }) {
  const { site, api } = await docsContext();
  return <CodeBlock code={snippetCode(kind, site, api)} />;
}
