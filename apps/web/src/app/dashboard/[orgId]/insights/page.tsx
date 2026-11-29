import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { InsightsView } from "@/components/app/views/insights-view";
import { parseRange } from "@/lib/insights";
import { Q, pageQueries } from "@/lib/query/queries";
import { Hydrate, read } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Insights" };

// A plain props type: PageProps<"/dashboard/[orgId]/insights"> only exists once Next regenerates its route types.
type Props = {
  params: Promise<{ orgId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

const first = (value: string | string[] | undefined) =>
  Array.isArray(value) ? value[0] : value;

export default function InsightsPage({ params, searchParams }: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {Promise.all([params, searchParams]).then(async ([{ orgId }, query]) => {
        // Only one of the organisation's own projects narrows the figures, as in the browser (see the sessions page).
        const wanted = first(query.project);
        const projects = wanted
          ? await read(Q.projects(orgId)).then(
              (answer) => answer.projects,
              () => [],
            )
          : [];
        const project = projects.some((p) => p.id === wanted)
          ? wanted
          : undefined;
        return (
          <Hydrate
            queries={pageQueries.insights(
              orgId,
              parseRange(first(query.days)),
              project,
            )}
          >
            <InsightsView orgId={orgId} />
          </Hydrate>
        );
      })}
    </Suspense>
  );
}
