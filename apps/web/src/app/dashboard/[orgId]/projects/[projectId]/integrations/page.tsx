import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { IntegrationsView } from "@/components/app/views/integrations-view";
import { NOTICES } from "@/components/integrations/notices";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Integrations" };

export default function IntegrationsPage({
  params,
  searchParams,
}: PageProps<"/dashboard/[orgId]/projects/[projectId]/integrations">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {Promise.all([params, searchParams]).then(
        ([{ orgId, projectId }, query]) => (
          <Hydrate queries={pageQueries.integrations(orgId, projectId)}>
            <IntegrationsView
              orgId={orgId}
              projectId={projectId}
              notice={
                typeof query.notice === "string"
                  ? (NOTICES[query.notice] ?? null)
                  : null
              }
              connection={
                typeof query.connection === "string" ? query.connection : null
              }
            />
          </Hydrate>
        ),
      )}
    </Suspense>
  );
}
