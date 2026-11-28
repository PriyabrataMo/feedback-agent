"use client";

import { Plug } from "lucide-react";
import { EmptyState, PageHeader, Section } from "@/components/app/bits";
import { ConnectCards } from "@/components/integrations/connect";
import { ConnectionCard } from "@/components/integrations/connection-card";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

/** The organisation's connections to Linear and GitHub: connected once here, used by any project. */
export function ConnectionsView({
  orgId,
  notice,
}: {
  orgId: string;
  /** What the provider's redirect back said, if it did. */
  notice: string | null;
}) {
  const { org } = useOrg(orgId);
  const { connections, providers } = useApi(Q.connections(org.id));
  const canEdit = atLeast(org.role, "admin");

  return (
    <>
      <PageHeader
        title="Integrations"
        description="Connect Linear and GitHub once for the whole organisation. Each project then chooses the team or repository its reports go to. Webhooks are set up per project."
      />
      {notice && (
        <p
          role="status"
          className="rounded-card border border-border bg-card px-4 py-3 text-body"
        >
          {notice}
        </p>
      )}
      {canEdit && (
        <Section
          title="Connect"
          description="Only owners and admins can connect or disconnect. Credentials are encrypted and never shown again."
        >
          <ConnectCards orgId={org.id} providers={providers} />
        </Section>
      )}
      <Section
        title="Connections"
        description="Disconnecting one removes it from every project that uses it."
      >
        {connections.length === 0 ? (
          <EmptyState
            icon={<Plug />}
            title="Nothing connected yet."
            body={
              canEdit
                ? "Connect Linear or GitHub above. Then, on a project's Integrations page, choose where its reports go."
                : "An owner or admin can connect Linear or GitHub here."
            }
          />
        ) : (
          <div className="space-y-4">
            {connections.map((connection) => (
              <ConnectionCard
                key={`${connection.id}:${connection.updatedAt ?? ""}`}
                orgId={org.id}
                connection={connection}
                canEdit={canEdit}
              />
            ))}
          </div>
        )}
      </Section>
    </>
  );
}
