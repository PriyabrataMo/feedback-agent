"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { PlayCircle } from "lucide-react";
import { EmptyState, ListSkeleton, PageHeader } from "@/components/app/bits";
import {
  SessionFilters,
  SessionsTable,
  useSessionParams,
} from "@/components/app/sessions";
import { useHydrated } from "@/components/app/until-hydrated";
import { Button } from "@/components/ui/button";
import type { Project } from "@/lib/platform";
import { useApiPages, useProjects } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";
import {
  isNarrowed,
  parseFilter,
  type SessionFilter,
} from "@/lib/sessions-filter";

const number = (n: number) => n.toLocaleString("en-US");

/** "50 sessions", or "Showing 50 of 237 sessions" while there is more to load ("1,000+" once the count hit its cap). */
function summary(
  shown: number,
  total: number | null,
  capped: boolean | null,
  more: boolean,
) {
  if (!more) return `${number(shown)} ${shown === 1 ? "session" : "sessions"}`;
  const of = total === null ? "" : ` of ${number(total)}${capped ? "+" : ""}`;
  return `Showing ${number(shown)}${of} sessions`;
}

function Results({
  orgId,
  filter,
  projects,
  nav,
}: {
  orgId: string;
  filter: SessionFilter;
  projects: Project[];
  nav: ReturnType<typeof useSessionParams>;
}) {
  const {
    data,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    isFetchNextPageError,
  } = useApiPages(Q.sessionList(orgId, filter));
  const ready = useHydrated();
  const sessions = data.pages.flatMap((page) => page.sessions);
  const { total, totalCapped } = data.pages[0]!;

  if (sessions.length === 0) {
    const narrowed = isNarrowed(filter);
    return (
      <EmptyState
        icon={<PlayCircle />}
        title={narrowed ? "No sessions match these filters" : "No sessions yet"}
        body={
          narrowed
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
        {summary(sessions.length, total, totalCapped, hasNextPage)}
      </p>
      <SessionsTable
        orgId={orgId}
        sessions={sessions}
        projectNames={Object.fromEntries(projects.map((p) => [p.id, p.name]))}
        order={filter.order ? "asc" : "desc"}
        onOrder={(order) => nav.set("order", order === "asc" ? "asc" : "")}
      />
      {hasNextPage && (
        <div className="flex flex-col items-center gap-2">
          {isFetchNextPageError && (
            <p role="alert" className="text-sm text-destructive">
              Could not load more sessions. Try again.
            </p>
          )}
          <Button
            variant="outline"
            disabled={!ready || isFetchingNextPage}
            onClick={() => void fetchNextPage()}
          >
            {isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        </div>
      )}
    </>
  );
}

function Filtered({ orgId }: { orgId: string }) {
  const projects = useProjects(orgId);
  const params = useSearchParams();
  const nav = useSessionParams();
  const { project, ...rest } = parseFilter((name) => params.get(name));
  // Only a project of this org is asked for; anything else shows every project.
  const picked = projects.find((p) => p.id === project);
  const filter: SessionFilter = picked ? { ...rest, project: picked.id } : rest;
  return (
    <>
      <SessionFilters
        projects={projects.map(({ id, name }) => ({ id, name }))}
        nav={nav}
      />
      {/* A change to the filters loads here, without blanking the page. */}
      <Suspense fallback={<ListSkeleton />}>
        <Results orgId={orgId} filter={filter} projects={projects} nav={nav} />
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
