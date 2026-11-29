import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { Shell, SidebarSkeleton, TopBarSkeleton } from "@/components/app/shell";
import { LAST_ORG_COOKIE, pickOrg } from "@/lib/last-org";
import { getMe } from "@/lib/server/data";

// A plain props type: PageProps only knows this route once Next regenerates its route types.
type Props = {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

/**
 * No organisation in the URL yet: go to the one used last, else the first, or set one up. A provider's
 * redirect back (see the integrations callback) lands here with a `notice`: carry it to the Integrations
 * page, the one place that shows it, rather than dropping it with the query.
 */
async function Entry({ searchParams }: Props): Promise<never> {
  const [me, jar, query] = await Promise.all([
    getMe(),
    cookies(),
    searchParams,
  ]);
  const org = pickOrg(me.orgs, jar.get(LAST_ORG_COOKIE)?.value);
  if (!org) redirect("/onboarding");
  redirect(
    typeof query.notice === "string" && query.notice
      ? `/dashboard/${org.id}/settings/integrations?notice=${encodeURIComponent(query.notice)}`
      : `/dashboard/${org.id}`,
  );
}

export default function DashboardIndex({ searchParams }: Props) {
  return (
    // The dashboard's own frame while the redirect is worked out, never an empty page.
    <Suspense
      fallback={
        <Shell sidebar={<SidebarSkeleton />} topbar={<TopBarSkeleton />}>
          <PageSkeleton />
        </Shell>
      }
    >
      <Entry searchParams={searchParams} />
    </Suspense>
  );
}
