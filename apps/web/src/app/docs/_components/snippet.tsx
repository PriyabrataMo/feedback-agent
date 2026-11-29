import { CodeBlock } from "@/components/app/copy";
import { snippets, type SnippetTab } from "@/lib/snippets";
import { API_ORIGIN, WEB_ORIGIN } from "../_lib/origins";

export const KEY_PLACEHOLDER = "pk_your_project_key";

type Kind = SnippetTab | "csp";

/** Install code with this environment's loader and API origins filled in, rendered with the page. */
export function Snippet({ kind }: { kind: Kind }) {
  if (kind === "csp")
    return (
      <CodeBlock
        code={`script-src   ${WEB_ORIGIN}
connect-src  ${API_ORIGIN}
             https://*.s3.ap-south-1.amazonaws.com
style-src   'unsafe-inline'`}
      />
    );
  return (
    <CodeBlock
      code={
        snippets(`${WEB_ORIGIN}/sdk/loader.js`, API_ORIGIN, KEY_PLACEHOLDER)[
          kind
        ]
      }
    />
  );
}
