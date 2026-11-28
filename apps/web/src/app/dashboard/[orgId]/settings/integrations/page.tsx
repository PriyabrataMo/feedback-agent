import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { ConnectionsView } from "@/components/app/views/connections-view";
import { NOTICES } from "@/components/integrations/notices";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Integrations" };

// A plain props type: PageProps only knows this route once Next regenerates its route types.
type Props = {
  params: Promise<{ orgId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

export default function ConnectionsPage({ params, searchParams }: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {Promise.all([params, searchParams]).then(([{ orgId }, query]) => (
        <Hydrate queries={pageQueries.connections(orgId)}>
          <ConnectionsView
            orgId={orgId}
            notice={
              typeof query.notice === "string"
                ? (NOTICES[query.notice] ?? null)
                : null
            }
          />
        </Hydrate>
      ))}
    </Suspense>
  );
}
