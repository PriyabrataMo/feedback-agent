import { snippets, type SnippetTab } from "@/lib/snippets";
import { OriginCode } from "./with-origins";

export const KEY_PLACEHOLDER = "pk_your_project_key";

type Kind = SnippetTab | "csp";

/** Install code with this environment's loader and API origins filled in, rendered with the page. */
export function Snippet({ kind }: { kind: Kind }) {
  if (kind === "csp")
    return (
      <OriginCode
        code={({ api, web }) => `script-src   ${web}
connect-src  ${api}
             https://*.s3.ap-south-1.amazonaws.com
style-src   'unsafe-inline'`}
      />
    );
  return (
    <OriginCode
      code={({ api, web }) =>
        snippets(`${web}/sdk/loader.js`, api, KEY_PLACEHOLDER)[kind]
      }
    />
  );
}
