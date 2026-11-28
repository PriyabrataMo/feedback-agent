import { Suspense } from "react";
import { Brand } from "@/components/app/brand";
import { NavLinks, OrgSwitcher, UserMenu } from "@/components/app/shell-nav";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import { Toaster } from "@/components/ui/sonner";
import { orgContext } from "@/lib/server/data";

async function Sidebar({
  params,
}: {
  params: LayoutProps<"/dashboard/[orgId]">["params"];
}) {
  const { orgId } = await params;
  const { me, org } = await orgContext(orgId);
  return (
    <>
      <OrgSwitcher orgs={me.orgs} current={org} />
      {org.status === "suspended" && (
        <p
          role="status"
          className="rounded-lg border border-destructive/40 px-2.5 py-2 text-xs text-destructive"
        >
          This organisation is suspended. Its widgets do not accept reports.
        </p>
      )}
      <NavLinks orgId={org.id} />
      <div className="mt-auto hidden md:block">
        <UserMenu user={me.user} />
      </div>
    </>
  );
}

function SidebarSkeleton() {
  return (
    <div className="space-y-2" aria-busy="true" aria-label="Loading">
      <div className="h-10 animate-pulse rounded-lg bg-muted" />
      <div className="h-8 animate-pulse rounded-lg bg-muted" />
      <div className="h-8 animate-pulse rounded-lg bg-muted" />
    </div>
  );
}

export default function OrgLayout({
  children,
  params,
}: LayoutProps<"/dashboard/[orgId]">) {
  return (
    <div className="sb-app flex min-h-screen flex-col bg-background text-foreground md:flex-row">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-card focus:px-3 focus:py-2 focus:text-sm"
      >
        Skip to content
      </a>
      <aside className="flex shrink-0 flex-col gap-4 border-b border-border px-4 py-4 md:sticky md:top-0 md:h-screen md:w-64 md:border-r md:border-b-0">
        <div className="flex items-center justify-between">
          <Brand href="/dashboard" />
          <ThemeToggle />
        </div>
        <Suspense fallback={<SidebarSkeleton />}>
          <Sidebar params={params} />
        </Suspense>
      </aside>
      <main id="main" className="min-w-0 flex-1">
        <div className="mx-auto w-full max-w-5xl space-y-6 px-5 py-8 md:px-10 md:py-10">
          {children}
        </div>
      </main>
      <Toaster position="bottom-right" />
    </div>
  );
}
