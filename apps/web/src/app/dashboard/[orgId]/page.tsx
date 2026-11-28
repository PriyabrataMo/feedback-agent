import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { ProjectsView } from "@/components/app/views/projects-view";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Projects" };

export default function ProjectsPage({
  params,
}: PageProps<"/dashboard/[orgId]">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {params.then(({ orgId }) => (
        <Hydrate queries={pageQueries.projects(orgId)}>
          <ProjectsView orgId={orgId} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
