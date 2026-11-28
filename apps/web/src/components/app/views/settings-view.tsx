"use client";

import { Suspense } from "react";
import { ListSkeleton, PageHeader, Section } from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import { LocalTime } from "@/components/app/local-time";
import { LeaveOrg, RenameOrg } from "@/components/app/org-settings";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

function AuditLog({ orgId }: { orgId: string }) {
  const { events } = useApi(Q.audit(orgId));
  const { members } = useApi(Q.members(orgId));
  // The log stores ids; show the person where they are still a member.
  const who = new Map(members.map((m) => [m.userId, m.name || m.email]));

  return (
    <Section
      flush
      title="Audit log"
      description="Who changed what in this organisation, newest first."
    >
      {events.length === 0 ? (
        <p className="p-5 text-base text-muted-foreground">
          Nothing recorded yet.
        </p>
      ) : (
        <div className="max-h-[28rem] overflow-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="pl-5">When</TableHead>
                <TableHead>Who</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Target</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {events.map((event) => (
                <TableRow key={event.id}>
                  <TableCell className="pl-5">
                    <LocalTime iso={event.at} />
                  </TableCell>
                  <TableCell>
                    {event.actor
                      ? (who.get(event.actor.id) ?? "Former member")
                      : "System"}
                  </TableCell>
                  <TableCell>
                    <code className="sb-code">{event.action}</code>
                  </TableCell>
                  <TableCell className="max-w-56 truncate pr-5 text-muted-foreground">
                    {event.target
                      ? Object.values(event.target).join(", ")
                      : "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </Section>
  );
}

export function SettingsView({ orgId }: { orgId: string }) {
  const { me, org } = useOrg(orgId);
  const admin = atLeast(org.role, "admin");

  return (
    <>
      <PageHeader
        title="Settings"
        description={
          <>
            Organisation ID <code className="sb-code">{org.id}</code>
          </>
        }
      />
      <Section title="General">
        <RenameOrg
          key={org.name}
          orgId={org.id}
          name={org.name}
          canEdit={admin}
        />
      </Section>

      {admin && (
        <Section
          title="API tokens"
          description="Credentials for the CLI, CI jobs and AI agents."
        >
          <LinkButton
            variant="outline"
            href={`/dashboard/${org.id}/settings/tokens`}
          >
            Manage tokens
          </LinkButton>
        </Section>
      )}

      {admin && (
        <Suspense fallback={<ListSkeleton />}>
          <AuditLog orgId={org.id} />
        </Suspense>
      )}

      <Section
        title="Leave organisation"
        description="The last owner cannot leave: make someone else an owner first."
      >
        <LeaveOrg orgId={org.id} userId={me.user.id} name={org.name} />
      </Section>
    </>
  );
}
