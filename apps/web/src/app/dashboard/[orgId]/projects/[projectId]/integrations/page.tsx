import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { IntegrationsView } from "@/components/app/views/integrations-view";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Integrations" };

const NOTICES: Record<string, string> = {
  connected: "Connected. Pick where reports should go below.",
  invalid_state: "That sign-in link expired or was already used. Start again.",
  provider_refused: "The provider refused the connection.",
  provider_unavailable: "The provider did not answer. Try again in a minute.",
  github_install_pending:
    "A GitHub organisation owner must approve the installation first.",
};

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
            />
          </Hydrate>
        ),
      )}
    </Suspense>
  );
}
