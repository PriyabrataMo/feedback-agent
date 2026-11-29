import type { Metadata } from "next";
import { Suspense } from "react";
import { NotFoundState, SessionSkeleton } from "@/components/app/bits";
import { SessionView } from "@/components/app/views/session-view";
import { Q, pageQueries } from "@/lib/query/queries";
import { Hydrate, found } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Session" };

export default function SessionPage({
  params,
}: PageProps<"/dashboard/[orgId]/sessions/[sessionId]">) {
  return (
    <Suspense fallback={<SessionSkeleton />}>
      {params.then(async ({ orgId, sessionId }) =>
        // The view can show nothing before the session is in, so waiting for it here costs no time.
        (await found(Q.session(orgId, sessionId))) ? (
          <Hydrate queries={pageQueries.session(orgId, sessionId)}>
            <SessionView orgId={orgId} sessionId={sessionId} />
          </Hydrate>
        ) : (
          <NotFoundState />
        ),
      )}
    </Suspense>
  );
}
