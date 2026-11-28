import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { Shell, SidebarSkeleton, TopBarSkeleton } from "@/components/app/shell";
import { LAST_ORG_COOKIE, pickOrg } from "@/lib/last-org";
import { getMe } from "@/lib/server/data";

/** No organisation in the URL yet: go to the one used last, else the first, or set one up. */
async function Entry(): Promise<never> {
  const [me, jar] = await Promise.all([getMe(), cookies()]);
  const org = pickOrg(me.orgs, jar.get(LAST_ORG_COOKIE)?.value);
  redirect(org ? `/dashboard/${org.id}` : "/onboarding");
}

export default function DashboardIndex() {
  return (
    // The dashboard's own frame while the redirect is worked out, never an empty page.
    <Suspense
      fallback={
        <Shell sidebar={<SidebarSkeleton />} topbar={<TopBarSkeleton />}>
          <PageSkeleton />
        </Shell>
      }
    >
      <Entry />
    </Suspense>
  );
}
