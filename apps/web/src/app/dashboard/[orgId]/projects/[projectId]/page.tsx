import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { ProjectView } from "@/components/app/views/project-view";
import { pageQueries } from "@/lib/query/queries";
import { publicApiUrl, publicOrigin } from "@/lib/server/data";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Project" };

export default function ProjectPage({
  params,
}: PageProps<"/dashboard/[orgId]/projects/[projectId]">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {params.then(async ({ orgId, projectId }) => (
        <Hydrate queries={pageQueries.project(orgId, projectId)}>
          <ProjectView
            orgId={orgId}
            projectId={projectId}
            origin={await publicOrigin()}
            apiUrl={publicApiUrl()}
          />
        </Hydrate>
      ))}
    </Suspense>
  );
}
