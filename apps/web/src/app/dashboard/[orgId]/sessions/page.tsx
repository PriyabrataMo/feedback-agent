import type { Metadata } from "next";
import { Suspense } from "react";
import { SessionsSkeleton } from "@/components/app/bits";
import { SessionsView } from "@/components/app/views/sessions-view";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Sessions" };

const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

export default function SessionsPage({
  params,
  searchParams,
}: PageProps<"/dashboard/[orgId]/sessions">) {
  return (
    <Suspense fallback={<SessionsSkeleton />}>
      {Promise.all([params, searchParams]).then(([{ orgId }, query]) => (
        <Hydrate
          queries={pageQueries.sessions(
            orgId,
            typeof query.project === "string" && ID.test(query.project)
              ? query.project
              : undefined,
          )}
        >
          <SessionsView orgId={orgId} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
