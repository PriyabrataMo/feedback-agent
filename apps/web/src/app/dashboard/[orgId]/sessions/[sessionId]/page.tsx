import type { Metadata } from "next";
import { Suspense } from "react";
import { SessionSkeleton } from "@/components/app/bits";
import { SessionView } from "@/components/app/views/session-view";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Session" };

export default function SessionPage({
  params,
}: PageProps<"/dashboard/[orgId]/sessions/[sessionId]">) {
  return (
    <Suspense fallback={<SessionSkeleton />}>
      {params.then(({ orgId, sessionId }) => (
        <Hydrate queries={pageQueries.session(orgId, sessionId)}>
          <SessionView orgId={orgId} sessionId={sessionId} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
