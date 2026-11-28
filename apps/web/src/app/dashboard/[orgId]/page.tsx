import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import {
  EmptyState,
  PageHeader,
  PageSkeleton,
  StatusDot,
} from "@/components/app/bits";
import { LocalTime } from "@/components/app/local-time";
import { NewProjectDialog } from "@/components/app/project-panels";
import { atLeast, type Project } from "@/lib/platform";
import { orgContext } from "@/lib/server/data";
import { load, seg } from "@/lib/server/session";

export const metadata: Metadata = { title: "Projects" };

async function Projects({
  params,
}: {
  params: PageProps<"/dashboard/[orgId]">["params"];
}) {
  const { orgId } = await params;
  const { org } = await orgContext(orgId);
  const { projects } = await load<{ projects: Project[] }>(
    `/orgs/${seg(org.id)}/projects`,
  );
  const canCreate = atLeast(org.role, "admin");

  return (
    <>
      <PageHeader
        title="Projects"
        description="A project is one product you embed Showbug in. Each has its own key, allowed origins and limits."
      >
        {canCreate && projects.length > 0 && (
          <NewProjectDialog orgId={org.id} />
        )}
      </PageHeader>
      {projects.length === 0 ? (
        <EmptyState
          title="Create your first project"
          body={
            canCreate
              ? "You get a public key and a script tag to paste into your site. It takes about two minutes."
              : "No projects yet. An admin or owner of this organisation can create one."
          }
        >
          {canCreate && <NewProjectDialog orgId={org.id} primary />}
        </EmptyState>
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2">
          {projects.map((project) => (
            <li key={project.id}>
              <Link
                href={`/dashboard/${org.id}/projects/${project.id}`}
                className="block h-full rounded-xl border border-border bg-card p-5 outline-none hover:border-foreground/30 focus-visible:ring-3 focus-visible:ring-ring/50"
              >
                <div className="flex items-start justify-between gap-3">
                  <h2 className="min-w-0 truncate text-base font-semibold">
                    {project.name}
                  </h2>
                  <StatusDot status={project.status} />
                </div>
                <p className="mt-2 truncate text-sm text-muted-foreground">
                  {project.allowedOrigins.length === 0
                    ? "No allowed origins yet"
                    : project.allowedOrigins.join(", ")}
                </p>
                <p className="mt-4 text-xs text-muted-foreground">
                  Created <LocalTime iso={project.createdAt} dateOnly />
                </p>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

export default function ProjectsPage({
  params,
}: PageProps<"/dashboard/[orgId]">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Projects params={params} />
    </Suspense>
  );
}
