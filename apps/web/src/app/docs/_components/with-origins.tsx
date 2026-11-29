import type { ReactNode } from "react";
import { CodeBlock } from "@/components/app/copy";
import { DOCS_ORIGINS, type Origins } from "../_lib/origins";

type Render = (origins: Origins) => ReactNode;

/** Renders `children` with the docs' origins (production's, see _lib/origins.ts). */
export function WithOrigins({ children }: { children: Render }) {
  return children(DOCS_ORIGINS);
}

/** A code block whose text names the docs' origins. */
export function OriginCode({ code }: { code: (origins: Origins) => string }) {
  return <CodeBlock code={code(DOCS_ORIGINS)} />;
}
