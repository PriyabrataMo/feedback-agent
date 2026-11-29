"use client";

import Link from "next/link";
import { Plug } from "lucide-react";
import { EmptyState, PageHeader, Section } from "@/components/app/bits";
import { AddCards } from "@/components/integrations/connect";
import { DeliveryLog } from "@/components/integrations/delivery-log";
import { DestinationCard } from "@/components/integrations/destination";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

export function IntegrationsView({
  orgId,
  projectId,
  notice,
  connection,
}: {
  orgId: string;
  projectId: string;
  /** What the provider's redirect back said, if it did. */
  notice: string | null;
  /** The connection the provider's redirect has just made, to carry on with. */
  connection: string | null;
}) {
  const { org } = useOrg(orgId);
  const project = useApi(Q.project(org.id, projectId));
  const overview = useApi(Q.integrations(org.id, projectId));
  const { connections } = useApi(Q.connections(org.id));
  // A delivery being sent, or due in the next half minute (as after "Retry now"), is looked at again until it settles.
  const { deliveries } = useApi(Q.deliveries(org.id, projectId), {
    refetchInterval: (query) =>
      query.state.data?.deliveries.some(
        (d) =>
          d.status === "running" ||
          (d.status === "pending" &&
            d.nextAttemptAt !== null &&
            Date.parse(d.nextAttemptAt) < Date.now() + 30_000),
      )
        ? 3000
        : false,
  });
  const canEdit = atLeast(org.role, "admin");
  const ids = { orgId: org.id, projectId: project.id };
  const empty = overview.destinations.length === 0;
  const returned = connections.find((c) => c.id === connection) ?? null;
  const add = (
    <AddCards
      ids={ids}
      providers={overview.providers}
      connections={connections}
      returned={returned}
    />
  );

  return (
    <>
      <PageHeader
        title="Integrations"
        description={`Where ${project.name}'s finished reports go. Each destination gets every report, retried until it lands.`}
      />
      {notice && (
        <p
          role="status"
          className="rounded-card border border-border bg-card px-4 py-3 text-body"
        >
          {notice}
        </p>
      )}
      {canEdit && !empty && (
        <Section
          title="Add a destination"
          description={
            <>
              Linear and GitHub send each finished report as an issue, through a
              connection your whole organisation shares: pick one you have or
              connect a new one. Only owners and admins can change integrations.{" "}
              <Link
                href={`/dashboard/${org.id}/settings/integrations`}
                className="font-medium text-primary underline-offset-2 hover:underline"
              >
                Manage connections
              </Link>
            </>
          }
        >
          {add}
        </Section>
      )}
      <Section title="Destinations">
        {empty ? (
          <EmptyState
            icon={<Plug />}
            title="Nothing connected yet."
            body={
              canEdit
                ? "Reports are recorded either way. Send each one to Linear or GitHub as an issue, through a connection your whole organisation shares, or to your own system with a webhook. Credentials are encrypted and never shown again."
                : "Reports are recorded either way. An owner or admin can connect Linear, GitHub or a webhook here."
            }
          >
            {canEdit && <div className="w-full max-w-4xl text-left">{add}</div>}
          </EmptyState>
        ) : (
          <div className="space-y-4">
            {overview.destinations.map((dest) => (
              <DestinationCard
                key={`${dest.id}:${dest.updatedAt ?? ""}`}
                ids={ids}
                dest={dest}
                canEdit={canEdit}
              />
            ))}
          </div>
        )}
      </Section>
      <Section
        flush
        title="Delivery log"
        description="The last 100 deliveries. Failed ones can be retried once the cause is fixed."
      >
        <DeliveryLog
          ids={ids}
          deliveries={deliveries}
          canEdit={canEdit}
          held={overview.destinations
            .filter((d) => d.status === "paused")
            .map((d) => d.id)}
        />
      </Section>
    </>
  );
}
