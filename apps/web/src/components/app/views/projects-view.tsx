"use client";

import { Suspense } from "react";
import { FolderKanban } from "lucide-react";
import {
  EmptyState,
  ListSkeleton,
  Lozenge,
  PageHeader,
  StatusDot,
} from "@/components/app/bits";
import {
  GettingStarted,
  useSetupShown,
} from "@/components/app/getting-started";
import { LocalTime } from "@/components/app/local-time";
import { PrefetchLink } from "@/components/app/prefetch-link";
import { NewProjectDialog } from "@/components/app/project-panels";
import { UsageBanner } from "@/components/app/views/usage-view";
import { atLeast, type Project, type Session } from "@/lib/platform";
import { useApi, useOrg, useProjects } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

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
      {/* Wraps rather than cuts: three of these share a phone's width. */}
      <dd className="mt-0.5 text-base font-semibold [overflow-wrap:anywhere]">
        {children}
      </dd>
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
    <article className="relative flex h-full flex-col rounded-card border border-border bg-card transition-shadow hover:shadow-md">
      <div className="flex items-start gap-3 p-5 pb-4">
        <span
          aria-hidden="true"
          className="grid size-10 shrink-0 place-items-center rounded-[4px] bg-lz-blue text-base font-bold text-lz-blue-fg"
        >
          {project.name[0]?.toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          {/* Long names and origins are cut to one line; the whole is in the tooltip. */}
          <h2
            className="truncate text-lg leading-snug font-semibold"
            title={project.name}
          >
            <PrefetchLink
              href={`/dashboard/${orgId}/projects/${project.id}`}
              // The link covers the card (::after), so its focus ring is drawn round the whole card, at once.
              className="outline-none after:absolute after:inset-0 after:rounded-card hover:underline focus-visible:after:ring-2 focus-visible:after:ring-ring"
            >
              {project.name}
            </PrefetchLink>
          </h2>
          <p
            className="truncate text-sm text-muted-foreground"
            title={project.allowedOrigins.join(", ") || undefined}
          >
            {project.allowedOrigins.length === 0
              ? "No allowed origins yet"
              : project.allowedOrigins.join(", ")}
          </p>
        </div>
        <StatusDot status={project.status} />
      </div>
      <dl className="grid grid-cols-3 gap-4 border-t border-border px-5 py-4">
        <Stat label="This month">
          {s.thisMonth} {s.thisMonth === 1 ? "session" : "sessions"}
        </Stat>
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

function NewProject({ orgId }: { orgId: string }) {
  const { org } = useOrg(orgId);
  const projects = useProjects(orgId);
  return atLeast(org.role, "admin") && projects.length > 0 ? (
    <NewProjectDialog orgId={orgId} primary />
  ) : null;
}

function ProjectList({ orgId }: { orgId: string }) {
  const { org } = useOrg(orgId);
  const projects = useProjects(orgId);
  const { sessions } = useApi(Q.sessions(orgId));
  const canCreate = atLeast(org.role, "admin");
  const setup = useSetupShown(orgId);

  if (projects.length === 0) {
    // The checklist above already starts with creating one.
    if (setup) return null;
    return (
      <EmptyState
        icon={<FolderKanban />}
        title="Create your first project"
        body={
          canCreate
            ? "You get a public key and a script tag to paste into your site. It takes about two minutes."
            : "No projects yet. An admin or owner of this organisation can create one."
        }
      >
        {canCreate && <NewProjectDialog orgId={orgId} primary />}
      </EmptyState>
    );
  }
  return (
    <ul className="grid gap-4 lg:grid-cols-2">
      {projects.map((project) => (
        // min-w-0: a grid item is as wide as its content unless told otherwise, and a long name would widen the page.
        <li key={project.id} className="min-w-0">
          <ProjectCard orgId={orgId} project={project} sessions={sessions} />
        </li>
      ))}
    </ul>
  );
}

/** The title shows at once; the projects fill in below it. */
export function ProjectsView({
  orgId,
  urls,
}: {
  orgId: string;
  /** Where the SDK is served from and the API it talks to, for the snippet in the checklist. */
  urls: { origin: string; apiUrl: string };
}) {
  return (
    <>
      <PageHeader
        title="Projects"
        description="A project is one product you embed Showbug in. Each has its own key, allowed origins and limits."
      >
        <Suspense fallback={null}>
          <NewProject orgId={orgId} />
        </Suspense>
      </PageHeader>
      <Suspense fallback={null}>
        <UsageBanner orgId={orgId} />
      </Suspense>
      <Suspense fallback={null}>
        <GettingStarted orgId={orgId} urls={urls} />
      </Suspense>
      <Suspense fallback={<ListSkeleton rows={4} />}>
        <ProjectList orgId={orgId} />
      </Suspense>
    </>
  );
}
