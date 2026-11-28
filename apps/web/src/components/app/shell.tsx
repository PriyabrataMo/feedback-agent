import { Brand } from "@/components/app/brand";

/**
 * The frame of every dashboard page: sidebar, top bar and content. Each slot can stream in on its own, so the
 * frame is on screen at once, whether it is the org layout or /dashboard working out where to go.
 */
export function Shell({
  sidebar,
  topbar,
  children,
}: {
  sidebar: React.ReactNode;
  topbar: React.ReactNode;
  children: React.ReactNode;
}) {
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
        {sidebar}
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-3 border-b border-border bg-background px-4 sm:px-6 lg:px-8">
          {topbar}
        </header>
        <main id="main" className="min-w-0 flex-1">
          <div className="mx-auto w-full max-w-7xl space-y-6 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}

export function SidebarSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div className="space-y-2" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="h-9 animate-pulse rounded-md bg-muted" />
      ))}
    </div>
  );
}

export function TopBarSkeleton() {
  return <div className="h-5 w-48 animate-pulse rounded bg-muted" />;
}
