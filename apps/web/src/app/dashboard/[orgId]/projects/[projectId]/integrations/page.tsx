import type { Metadata } from "next";
import { Suspense } from "react";
import { PageHeader, PageSkeleton, Section } from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import { ConnectCards } from "@/components/integrations/connect";
import { DeliveryLog } from "@/components/integrations/delivery-log";
import { DestinationCard } from "@/components/integrations/destination";
import type {
  Delivery,
  Destination,
  Providers,
} from "@/components/integrations/types";
import { atLeast, type Project } from "@/lib/platform";
import { orgContext } from "@/lib/server/data";
import { load, seg } from "@/lib/server/session";

export const metadata: Metadata = { title: "Integrations" };

type Props = PageProps<"/dashboard/[orgId]/projects/[projectId]/integrations">;

const NOTICES: Record<string, string> = {
  connected: "Connected. Pick where reports should go below.",
  invalid_state: "That sign-in link expired or was already used. Start again.",
  provider_refused: "The provider refused the connection.",
  provider_unavailable: "The provider did not answer. Try again in a minute.",
  github_install_pending:
    "A GitHub organisation owner must approve the installation first.",
};

async function IntegrationsView({ params, searchParams }: Props) {
  const { orgId, projectId } = await params;
  const query = await searchParams;
  const { org } = await orgContext(orgId);
  const base = `/orgs/${seg(org.id)}/projects/${seg(projectId)}`;
  const [project, overview, { deliveries }] = await Promise.all([
    load<Project>(base),
    load<{ destinations: Destination[]; providers: Providers }>(
      `${base}/integrations`,
    ),
    load<{ deliveries: Delivery[] }>(`${base}/integrations/deliveries`),
  ]);
  const canEdit = atLeast(org.role, "admin");
  const ids = { orgId: org.id, projectId: project.id };
  const notice =
    typeof query.notice === "string" ? NOTICES[query.notice] : null;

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

export default function IntegrationsPage(props: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <IntegrationsView {...props} />
    </Suspense>
  );
}
