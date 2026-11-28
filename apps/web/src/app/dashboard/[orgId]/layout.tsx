import { Suspense } from "react";
import { Brand } from "@/components/app/brand";
import {
  Breadcrumbs,
  MobileNav,
  OrgSwitcher,
  SearchBox,
  SideNav,
  UserMenu,
} from "@/components/app/shell-nav";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import { Toaster } from "@/components/ui/sonner";
import { getProjects, orgContext } from "@/lib/server/data";

type Params = LayoutProps<"/dashboard/[orgId]">["params"];

async function shell(params: Params) {
  const { orgId } = await params;
  const { me, org } = await orgContext(orgId);
  const projects = (await getProjects(org.id)).map(({ id, name }) => ({
    id,
    name,
  }));
  return { me, org, projects };
}

async function Sidebar({ params }: { params: Params }) {
  const { me, org, projects } = await shell(params);
  return (
    <>
      <OrgSwitcher orgs={me.orgs} current={org} />
      {org.status === "suspended" && (
        <p
          role="status"
          className="rounded-md bg-lz-red px-3 py-2 text-sm font-medium text-lz-red-fg"
        >
          This organisation is suspended. Its widgets do not accept reports.
        </p>
      )}
      <SideNav orgId={org.id} projects={projects} />
    </>
  );
}

async function TopBar({ params }: { params: Params }) {
  const { me, org, projects } = await shell(params);
  return (
    <>
      <MobileNav orgId={org.id} projects={projects} />
      <Breadcrumbs org={org} projects={projects} />
      <div className="ml-auto flex items-center gap-2">
        <SearchBox orgId={org.id} />
        <ThemeToggle className="grid size-9 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring [&_svg]:size-[18px]" />
        <UserMenu user={me.user} />
      </div>
    </>
  );
}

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
          <Sidebar params={params} />
        </Suspense>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-3 border-b border-border bg-background px-4 md:px-8">
          <Suspense
            fallback={
              <div className="h-5 w-48 animate-pulse rounded bg-muted" />
            }
          >
            <TopBar params={params} />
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
