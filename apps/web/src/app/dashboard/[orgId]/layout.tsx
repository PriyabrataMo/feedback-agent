import { Suspense } from "react";
import { Brand } from "@/components/app/brand";
import { Sidebar, TopBar } from "@/components/app/shell-nav";
import { Toaster } from "@/components/ui/sonner";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

type Params = LayoutProps<"/dashboard/[orgId]">["params"];

/** The frame reads who you are and the projects; both halves of it share one set of API calls. */
const frame = (params: Params, children: (orgId: string) => React.ReactNode) =>
  params.then(({ orgId }) => (
    <Hydrate queries={pageQueries.shell(orgId)}>{children(orgId)}</Hydrate>
  ));

function Skeleton({ rows }: { rows: number }) {
  return (
    <div className="space-y-2" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="h-9 animate-pulse rounded-md bg-muted" />
      ))}
    </div>
  );
}

export default function OrgLayout({
  children,
  params,
}: LayoutProps<"/dashboard/[orgId]">) {
  return (
    <div className="sb-app flex min-h-screen bg-background text-foreground">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-sm focus:font-semibold focus:text-primary-foreground"
      >
        Skip to content
      </a>
      <aside className="sticky top-0 hidden h-screen w-64 shrink-0 flex-col gap-4 overflow-y-auto border-r border-border bg-sidebar px-3 pb-4 md:flex">
        <div className="-mx-3 flex h-14 shrink-0 items-center border-b border-border px-5">
          <Brand href="/dashboard" className="text-base" />
        </div>
        <Suspense fallback={<Skeleton rows={5} />}>
          {frame(params, (orgId) => (
            <Sidebar orgId={orgId} />
          ))}
        </Suspense>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-3 border-b border-border bg-background px-4 md:px-8">
          <Suspense
            fallback={
              <div className="h-5 w-48 animate-pulse rounded bg-muted" />
            }
          >
            {frame(params, (orgId) => (
              <TopBar orgId={orgId} />
            ))}
          </Suspense>
        </header>
        <main id="main" className="min-w-0 flex-1">
          <div className="mx-auto w-full max-w-7xl space-y-6 px-4 py-6 md:px-8 md:py-8">
            {children}
          </div>
        </main>
      </div>
      <Toaster position="bottom-right" />
    </div>
  );
}
