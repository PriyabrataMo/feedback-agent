"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { PlayCircle } from "lucide-react";
import { cn } from "@/lib/cn";
import { EmptyState, ListSkeleton, PageHeader } from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import { NewProjectDialog } from "@/components/app/project-panels";
import {
  SessionFilters,
  SessionsTable,
  useSessionParams,
} from "@/components/app/sessions";
import { useHydrated } from "@/components/app/until-hydrated";
import { Button } from "@/components/ui/button";
import { atLeast, type Member, type Project } from "@/lib/platform";
import { useApi, useApiPages, useOrg, useProjects } from "@/lib/query/hooks";
import { Q, seg } from "@/lib/query/queries";
import {
  forProjects,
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

/**
 * How many sessions the filters match, in a live region that stays mounted while they change (a filter change
 * is a transition, so this keeps its node), so a screen reader hears the new count or that nothing matches.
 */
function Count({ orgId, filter }: { orgId: string; filter: SessionFilter }) {
  const { data, hasNextPage } = useApiPages(Q.sessionList(orgId, filter));
  const shown = data.pages.reduce((n, page) => n + page.sessions.length, 0);
  const { total, totalCapped } = data.pages[0]!;
  return (
    <p
      role="status"
      className={cn("text-sm text-muted-foreground", shown === 0 && "sr-only")}
    >
      {shown === 0
        ? isNarrowed(filter)
          ? "No sessions match these filters"
          : "No sessions yet"
        : summary(shown, total, totalCapped, hasNextPage)}
    </p>
  );
}

function Results({
  orgId,
  filter,
  projects,
  members,
  meId,
  canTriage,
  canCreate,
  nav,
}: {
  orgId: string;
  filter: SessionFilter;
  projects: Project[];
  members: Member[];
  meId: string;
  canTriage: boolean;
  canCreate: boolean;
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
              ? canCreate
                ? "Create a project and add its snippet to your site. Reports show up here as soon as someone records one."
                : "No projects yet. An admin or owner of this organisation can create one."
              : "Reports show up here as soon as someone clicks “Report a problem” on a page with your snippet. Nothing yet? Check that the snippet is on the page and its origin is allowed."
        }
      >
        {narrowed ? (
          <Button variant="outline" disabled={!ready} onClick={nav.clear}>
            Clear filters
          </Button>
        ) : projects.length === 0 ? (
          canCreate && <NewProjectDialog orgId={orgId} primary />
        ) : (
          <div className="flex flex-wrap justify-center gap-2">
            <LinkButton
              href={`/dashboard/${orgId}/projects/${seg(projects[0]!.id)}#install`}
            >
              Get the snippet
            </LinkButton>
            <LinkButton
              variant="outline"
              href="/docs/troubleshooting#no-reports"
            >
              Troubleshooting
            </LinkButton>
          </div>
        )}
      </EmptyState>
    );
  }
  return (
    <>
      <SessionsTable
        // Another filter is another list: the ticks and the cursor start over.
        key={JSON.stringify(filter)}
        orgId={orgId}
        sessions={sessions}
        projectNames={Object.fromEntries(projects.map((p) => [p.id, p.name]))}
        members={members}
        meId={meId}
        canTriage={canTriage}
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
  const { me, org } = useOrg(orgId);
  const projects = useProjects(orgId);
  const { members } = useApi(Q.members(orgId));
  const canTriage = atLeast(org.role, "member");
  const canCreate = atLeast(org.role, "admin");
  const params = useSearchParams();
  const nav = useSessionParams();
  const filter = forProjects(
    parseFilter((name) => params.get(name)),
    projects,
  );
  return (
    <>
      <SessionFilters
        orgId={orgId}
        projects={projects.map(({ id, name }) => ({ id, name }))}
        members={members}
        meId={me.user.id}
        nav={nav}
      />
      {/* A change to the filters loads here, without blanking the page. */}
      <Suspense fallback={<ListSkeleton />}>
        <Count orgId={orgId} filter={filter} />
        <Results
          orgId={orgId}
          filter={filter}
          projects={projects}
          members={members}
          meId={me.user.id}
          canTriage={canTriage}
          canCreate={canCreate}
          nav={nav}
        />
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
