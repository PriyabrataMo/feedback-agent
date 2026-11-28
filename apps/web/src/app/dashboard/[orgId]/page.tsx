import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { FolderKanban } from "lucide-react";
import {
  EmptyState,
  Lozenge,
  PageHeader,
  PageSkeleton,
  StatusDot,
} from "@/components/app/bits";
import { LocalTime } from "@/components/app/local-time";
import { NewProjectDialog } from "@/components/app/project-panels";
import { atLeast, type Project, type Session } from "@/lib/platform";
import { getProjects, getSessions, orgContext } from "@/lib/server/data";

export const metadata: Metadata = { title: "Projects" };

function stats(project: Project, sessions: Session[]) {
  const mine = sessions.filter((s) => s.projectId === project.id);
  const month = new Date();
  month.setUTCDate(1);
  month.setUTCHours(0, 0, 0, 0);
  return {
    thisMonth: mine.filter((s) => Date.parse(s.startedAt) >= month.getTime())
      .length,
    last: mine.reduce<string | null>(
      (latest, s) => (!latest || s.startedAt > latest ? s.startedAt : latest),
      null,
    ),
    created: mine.filter((s) => s.ticketStatus === "created").length,
    failed: mine.filter((s) => s.ticketStatus === "failed").length,
  };
}

function Stat({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 truncate text-base font-semibold">{children}</dd>
    </div>
  );
}

function ProjectCard({
  orgId,
  project,
  sessions,
}: {
  orgId: string;
  project: Project;
  sessions: Session[];
}) {
  const s = stats(project, sessions);
  return (
    <article className="relative flex h-full flex-col rounded-lg border border-border bg-card transition-shadow hover:shadow-md focus-within:ring-2 focus-within:ring-ring">
      <div className="flex items-start gap-3 p-5 pb-4">
        <span
          aria-hidden="true"
          className="grid size-10 shrink-0 place-items-center rounded-[4px] bg-lz-blue text-base font-bold text-lz-blue-fg"
        >
          {project.name[0]?.toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-lg leading-snug font-semibold">
            <Link
              href={`/dashboard/${orgId}/projects/${project.id}`}
              className="outline-none after:absolute after:inset-0 hover:underline"
            >
              {project.name}
            </Link>
          </h2>
          <p className="truncate text-sm text-muted-foreground">
            {project.allowedOrigins.length === 0
              ? "No allowed origins yet"
              : project.allowedOrigins.join(", ")}
          </p>
        </div>
        <StatusDot status={project.status} />
      </div>
      <dl className="grid grid-cols-3 gap-4 border-t border-border px-5 py-4">
        <Stat label="This month">{s.thisMonth} sessions</Stat>
        <Stat label="Last report">
          {s.last ? <LocalTime iso={s.last} dateOnly /> : "None yet"}
        </Stat>
        <div className="min-w-0">
          <dt className="text-sm text-muted-foreground">Tickets</dt>
          <dd className="mt-1 flex flex-wrap gap-1">
            {s.created + s.failed === 0 ? (
              <span className="text-base font-semibold">None</span>
            ) : (
              <>
                {s.created > 0 && (
                  <Lozenge tone="green">{s.created} created</Lozenge>
                )}
                {s.failed > 0 && (
                  <Lozenge tone="red">{s.failed} failed</Lozenge>
                )}
              </>
            )}
          </dd>
        </div>
      </dl>
    </article>
  );
}

async function Projects({
  params,
}: {
  params: PageProps<"/dashboard/[orgId]">["params"];
}) {
  const { orgId } = await params;
  const { org } = await orgContext(orgId);
  const [projects, sessions] = await Promise.all([
    getProjects(org.id),
    getSessions(org.id),
  ]);
  const canCreate = atLeast(org.role, "admin");

  return (
    <>
      <PageHeader
        title="Projects"
        description="A project is one product you embed Showbug in. Each has its own key, allowed origins and limits."
      >
        {canCreate && projects.length > 0 && (
          <NewProjectDialog orgId={org.id} primary />
        )}
      </PageHeader>
      {projects.length === 0 ? (
        <EmptyState
          icon={<FolderKanban />}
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
        <ul className="grid gap-4 lg:grid-cols-2">
          {projects.map((project) => (
            <li key={project.id}>
              <ProjectCard
                orgId={org.id}
                project={project}
                sessions={sessions}
              />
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
