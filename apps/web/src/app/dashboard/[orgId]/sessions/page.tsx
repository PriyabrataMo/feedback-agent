import type { Metadata } from "next";
import { Suspense } from "react";
import { PlayCircle } from "lucide-react";
import { EmptyState, PageHeader, PageSkeleton } from "@/components/app/bits";
import { SessionFilters, SessionsTable } from "@/components/app/sessions";
import { getProjects, getSessions, orgContext } from "@/lib/server/data";

export const metadata: Metadata = { title: "Sessions" };

type Props = PageProps<"/dashboard/[orgId]/sessions">;

const one = (value: string | string[] | undefined) =>
  typeof value === "string" ? value : "";

/** The cut-off for a "last N days" filter, or 0 for any time. */
const daysAgo = (days: number) => (days ? Date.now() - days * 86_400_000 : 0);

async function Sessions({ params, searchParams }: Props) {
  const [{ orgId }, query] = await Promise.all([params, searchParams]);
  const { org } = await orgContext(orgId);
  const projects = await getProjects(org.id);
  // Only a project of this org is passed on; anything else shows every project.
  const picked = projects.find((project) => project.id === query.project);
  const all = await getSessions(org.id, picked?.id);

  const status = one(query.status);
  const days = Number(one(query.range)) || 0;
  const q = one(query.q).trim().toLowerCase();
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

  return (
    <>
      <PageHeader
        title="Sessions"
        description="Every report your users recorded: the replay, what they said and what the page was doing."
      />
      <SessionFilters
        projects={projects.map(({ id, name }) => ({ id, name }))}
      />
      {sessions.length === 0 ? (
        <EmptyState
          icon={<PlayCircle />}
          title={
            filtered ? "No sessions match these filters" : "No sessions yet"
          }
          body={
            filtered
              ? "Change or clear the filters above to see more."
              : projects.length === 0
                ? "Create a project and add the snippet to your site. Reports show up here as soon as someone records one."
                : "Reports show up here as soon as someone clicks “Report a problem” on a page with your snippet."
          }
        />
      ) : (
        <>
          <p className="text-sm text-muted-foreground" aria-live="polite">
            {sessions.length} {sessions.length === 1 ? "session" : "sessions"}
            {filtered && ` of ${all.length}`}
          </p>
          <SessionsTable
            orgId={org.id}
            sessions={sessions}
            projectNames={Object.fromEntries(
              projects.map((p) => [p.id, p.name]),
            )}
          />
        </>
      )}
    </>
  );
}

export default function SessionsPage(props: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Sessions {...props} />
    </Suspense>
  );
}
