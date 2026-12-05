import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { UsageView } from "@/components/app/views/usage-view";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";
import { isPeriod } from "@/lib/usage";

export const metadata: Metadata = { title: "Usage" };

// A plain props type: PageProps<"/dashboard/[orgId]/settings/usage"> only exists once Next regenerates its route types.
type Props = {
  params: Promise<{ orgId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

export default function UsagePage({ params, searchParams }: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {Promise.all([params, searchParams]).then(([{ orgId }, query]) => {
        const asked = Array.isArray(query.period)
          ? query.period[0]
          : query.period;
        return (
          // The prefetch skips the usage read for members (minRole): the view tells them it is for admins.
          <Hydrate
            queries={pageQueries.usage(
              orgId,
              isPeriod(asked) ? asked : undefined,
            )}
          >
            <UsageView orgId={orgId} />
          </Hydrate>
        );
      })}
    </Suspense>
  );
}
