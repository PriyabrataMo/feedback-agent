import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { MembersView } from "@/components/app/views/members-view";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Members" };

export default function MembersPage({
  params,
}: PageProps<"/dashboard/[orgId]/members">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {params.then(({ orgId }) => (
        <Hydrate queries={pageQueries.members(orgId)}>
          <MembersView orgId={orgId} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
