"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { PlayCircle } from "lucide-react";
import { EmptyState, ListSkeleton, PageHeader } from "@/components/app/bits";
import { SessionFilters, SessionsTable } from "@/components/app/sessions";
import type { Project } from "@/lib/platform";
import { useApi, useProjects } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

/** The cut-off for a "last N days" filter, or 0 for any time. */
const daysAgo = (days: number) => (days ? Date.now() - days * 86_400_000 : 0);

function Results({
  orgId,
  projectId,
  projects,
}: {
  orgId: string;
  projectId?: string;
  projects: Project[];
}) {
  const params = useSearchParams();
  const { sessions: all } = useApi(Q.sessions(orgId, projectId));

  const status = params.get("status") ?? "";
  const days = Number(params.get("range")) || 0;
  const q = (params.get("q") ?? "").trim().toLowerCase();
  const since = daysAgo(days);
  const sessions = all.filter(
    (s) =>
      (!status || s.status === status) &&
      (!since || Date.parse(s.startedAt) >= since) &&
      (!q ||
        [s.summary, s.url, s.endUser?.userId, s.id].some((v) =>
          v?.toLowerCase().includes(q),
        )),
  );
  const filtered = sessions.length !== all.length;

  if (sessions.length === 0) {
    return (
      <EmptyState
        icon={<PlayCircle />}
        title={filtered ? "No sessions match these filters" : "No sessions yet"}
        body={
          filtered
            ? "Change or clear the filters above to see more."
            : projects.length === 0
              ? "Create a project and add the snippet to your site. Reports show up here as soon as someone records one."
              : "Reports show up here as soon as someone clicks “Report a problem” on a page with your snippet."
        }
      />
    );
  }
  return (
    <>
      <p className="text-sm text-muted-foreground" aria-live="polite">
        {sessions.length} {sessions.length === 1 ? "session" : "sessions"}
        {filtered && ` of ${all.length}`}
      </p>
      <SessionsTable
        orgId={orgId}
        sessions={sessions}
        projectNames={Object.fromEntries(projects.map((p) => [p.id, p.name]))}
      />
    </>
  );
}

function Filtered({ orgId }: { orgId: string }) {
  const projects = useProjects(orgId);
  const params = useSearchParams();
  // Only a project of this org is asked for; anything else shows every project.
  const picked = projects.find(
    (project) => project.id === params.get("project"),
  );
  return (
    <>
      <SessionFilters
        projects={projects.map(({ id, name }) => ({ id, name }))}
      />
      {/* A filter that needs another project's sessions loads here, without blanking the page. */}
      <Suspense fallback={<ListSkeleton />}>
        <Results orgId={orgId} projectId={picked?.id} projects={projects} />
      </Suspense>
    </>
  );
}

/** The title shows at once; the filters and the list fill in below it. */
export function SessionsView({ orgId }: { orgId: string }) {
  return (
    <>
      <PageHeader
        title="Sessions"
        description="Every report your users recorded: the replay, what they said and what the page was doing."
      />
      <Suspense fallback={<ListSkeleton />}>
        <Filtered orgId={orgId} />
      </Suspense>
    </>
  );
}
