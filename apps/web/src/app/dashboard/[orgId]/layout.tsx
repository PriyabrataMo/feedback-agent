import { Suspense } from "react";
import { Shell, SidebarSkeleton, TopBarSkeleton } from "@/components/app/shell";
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

export default function OrgLayout({
  children,
  params,
}: LayoutProps<"/dashboard/[orgId]">) {
  return (
    <>
      <Shell
        sidebar={
          <Suspense fallback={<SidebarSkeleton />}>
            {frame(params, (orgId) => (
              <Sidebar orgId={orgId} />
            ))}
          </Suspense>
        }
        topbar={
          <Suspense fallback={<TopBarSkeleton />}>
            {frame(params, (orgId) => (
              <TopBar orgId={orgId} />
            ))}
          </Suspense>
        }
      >
        {children}
      </Shell>
      <Toaster position="bottom-center" />
    </>
  );
}
