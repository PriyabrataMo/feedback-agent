import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { NotificationsView } from "@/components/app/views/notifications-view";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Notifications" };

// A plain props type: PageProps<"/dashboard/[orgId]/settings/notifications"> only exists once Next regenerates its route types.
type Props = { params: Promise<{ orgId: string }> };

export default function NotificationsPage({ params }: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {params.then(({ orgId }) => (
        <Hydrate queries={pageQueries.notifications(orgId)}>
          <NotificationsView orgId={orgId} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
