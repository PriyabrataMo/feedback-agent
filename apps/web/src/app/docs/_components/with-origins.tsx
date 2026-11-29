import { Suspense, type ReactNode } from "react";
import { CodeBlock } from "@/components/app/copy";
import { origins, type Origins } from "../_lib/origins";

type Render = (origins: Origins) => ReactNode;

async function Resolved({ render }: { render: Render }) {
  return render(await origins());
}

/**
 * Renders `children` with this environment's origins. The env is read per request, so this part is a dynamic
 * hole streamed in the same response while the page around it stays prerendered.
 */
export function WithOrigins({ children }: { children: Render }) {
  return (
    <Suspense>
      <Resolved render={children} />
    </Suspense>
  );
}

/** A code block whose text names this environment's origins. */
export function OriginCode({ code }: { code: (origins: Origins) => string }) {
  return <WithOrigins>{(o) => <CodeBlock code={code(o)} />}</WithOrigins>;
}
