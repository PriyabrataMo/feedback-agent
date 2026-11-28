import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/app/bits";
import { SettingsView } from "@/components/app/views/settings-view";
import { pageQueries } from "@/lib/query/queries";
import { Hydrate } from "@/lib/server/prefetch";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage({
  params,
}: PageProps<"/dashboard/[orgId]/settings">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      {params.then(({ orgId }) => (
        <Hydrate queries={pageQueries.settings(orgId)}>
          <SettingsView orgId={orgId} />
        </Hydrate>
      ))}
    </Suspense>
  );
}
