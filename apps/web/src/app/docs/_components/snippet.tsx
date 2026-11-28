import { connection } from "next/server";
import { Suspense } from "react";
import { CodeBlock } from "@/components/app/copy";
import { publicApiUrl, publicOrigin } from "@/lib/server/data";
import { snippets, type SnippetTab } from "@/lib/snippets";

export const KEY_PLACEHOLDER = "pk_your_project_key";

type Kind = SnippetTab | "csp";

/**
 * Install code with this environment's loader and API origins filled in. They are only known at run
 * time, so only this block renders per request; the rest of the page stays static.
 */
export function Snippet({ kind }: { kind: Kind }) {
  return (
    <Suspense fallback={<CodeBlock code="Loading…" />}>
      <Live kind={kind} />
    </Suspense>
  );
}

async function Live({ kind }: { kind: Kind }) {
  await connection();
  const origin = await publicOrigin();
  const api = publicApiUrl();
  if (kind === "csp")
    return (
      <CodeBlock
        code={`script-src   ${origin}
connect-src  ${api}
             https://api.openai.com
             https://*.s3.ap-south-1.amazonaws.com
style-src   'unsafe-inline'`}
      />
    );
  return (
    <CodeBlock
      code={snippets(`${origin}/sdk/loader.js`, api, KEY_PLACEHOLDER)[kind]}
    />
  );
}
