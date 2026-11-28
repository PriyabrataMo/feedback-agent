import type { Metadata } from "next";
import { Suspense } from "react";
import { SessionsSkeleton } from "@/components/app/bits";
import { SessionsView } from "@/components/app/views/sessions-view";
import { pageQueries } from "@/lib/query/queries";
import { parseFilter } from "@/lib/sessions-filter";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Sessions" };

export default function SessionsPage({
  params,
  searchParams,
}: PageProps<"/dashboard/[orgId]/sessions">) {
  return (
    <Suspense fallback={<SessionsSkeleton />}>
      {Promise.all([params, searchParams]).then(([{ orgId }, query]) => (
        // The first page of exactly the list this address asks for, started now and streamed in as it lands.
        <Hydrate
          queries={pageQueries.sessions(
            orgId,
            parseFilter((name) => query[name]),
          )}
        >
          <SessionsView orgId={orgId} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
