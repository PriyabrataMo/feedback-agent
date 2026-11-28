import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { TokensView } from "@/components/app/views/tokens-view";
import { pageQueries } from "@/lib/query/queries";
import { publicApiUrl } from "@/lib/server/data";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "API tokens" };

// A plain props type: PageProps<"/dashboard/[orgId]/settings/tokens"> only exists once Next regenerates its route types.
type Props = { params: Promise<{ orgId: string }> };

export default function TokensPage({ params }: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {params.then(({ orgId }) => (
        <Hydrate queries={pageQueries.tokens(orgId)}>
          <TokensView orgId={orgId} apiUrl={publicApiUrl()} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
