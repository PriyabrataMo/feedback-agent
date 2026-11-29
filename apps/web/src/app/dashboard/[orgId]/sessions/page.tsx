import type { Metadata } from "next";
import { Suspense } from "react";
import { SessionsSkeleton } from "@/components/app/bits";
import { SessionsView } from "@/components/app/views/sessions-view";
import { Q, pageQueries } from "@/lib/query/queries";
import {
  forProjects,
  parseFilter,
  type SessionFilter,
} from "@/lib/sessions-filter";
import { Hydrate, read } from "@/lib/server/prefetch";

/**
 * The filter the list will use. A project in the address counts only if it is one of the organisation's, as in
 * the browser: otherwise the server would prefetch a list the browser never reads, and rendering the one it
 * does read would fail on the server (React error #419 in the console).
 */
async function listFilter(
  orgId: string,
  filter: SessionFilter,
): Promise<SessionFilter> {
  if (!filter.project) return filter;
  const projects = await read(Q.projects(orgId)).then(
    (answer) => answer.projects,
    () => null,
  );
  return projects ? forProjects(filter, projects) : filter;
}

export const metadata: Metadata = { title: "Sessions" };

export default function SessionsPage({
  params,
  searchParams,
}: PageProps<"/dashboard/[orgId]/sessions">) {
  return (
    <Suspense fallback={<SessionsSkeleton />}>
      {Promise.all([params, searchParams]).then(async ([{ orgId }, query]) => (
        // The first page of exactly the list this address asks for, started now and streamed in as it lands.
        <Hydrate
          queries={pageQueries.sessions(
            orgId,
            await listFilter(
              orgId,
              parseFilter((name) => query[name]),
            ),
          )}
        >
          <SessionsView orgId={orgId} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
