"use client";

import { PageHeader, Section } from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import { ConnectCards } from "@/components/integrations/connect";
import { DeliveryLog } from "@/components/integrations/delivery-log";
import { DestinationCard } from "@/components/integrations/destination";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

export function IntegrationsView({
  orgId,
  projectId,
  notice,
}: {
  orgId: string;
  projectId: string;
  /** What the provider's redirect back said, if it did. */
  notice: string | null;
}) {
  const { org } = useOrg(orgId);
  const project = useApi(Q.project(org.id, projectId));
  const overview = useApi(Q.integrations(org.id, projectId));
  const { deliveries } = useApi(Q.deliveries(org.id, projectId));
  const canEdit = atLeast(org.role, "admin");
  const ids = { orgId: org.id, projectId: project.id };

  return (
    <>
      <PageHeader
        title="Integrations"
        description={`Where ${project.name}'s finished reports go. Each destination gets every report, retried until it lands.`}
      >
        <LinkButton href={`/dashboard/${org.id}/projects/${project.id}`}>
          Back to project
        </LinkButton>
      </PageHeader>
      {notice && (
        <p
          role="status"
          className="rounded-lg border border-border bg-card px-4 py-3 text-[0.9375rem]"
        >
          {notice}
        </p>
      )}
      {canEdit && (
        <Section
          title="Connect"
          description="Only owners and admins can connect or change integrations. Credentials are encrypted and never shown again."
        >
          <ConnectCards ids={ids} providers={overview.providers} />
        </Section>
      )}
      <Section title="Destinations">
        {overview.destinations.length === 0 ? (
          <p className="text-base text-muted-foreground">
            Nothing connected yet.
          </p>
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
        <DeliveryLog ids={ids} deliveries={deliveries} canEdit={canEdit} />
      </Section>
    </>
  );
}
