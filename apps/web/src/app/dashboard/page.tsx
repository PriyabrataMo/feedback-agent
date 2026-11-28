import { redirect } from "next/navigation";
import { Suspense } from "react";
import { getMe } from "@/lib/server/data";

/** No organisation in the URL yet: go to the first one, or set one up. */
async function Entry(): Promise<never> {
  const me = await getMe();
  redirect(me.orgs[0] ? `/dashboard/${me.orgs[0].id}` : "/onboarding");
}

export default function DashboardIndex() {
  return (
    <div className="sb-app min-h-screen bg-background">
      <Suspense fallback={null}>
        <Entry />
      </Suspense>
    </div>
  );
}
