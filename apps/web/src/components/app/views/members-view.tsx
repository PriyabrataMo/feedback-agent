"use client";

import { Suspense, useRef } from "react";
import { ListSkeleton, PageHeader, Section } from "@/components/app/bits";
import { InvitePanel, MembersTable } from "@/components/app/people-panels";
import { atLeast, type Role } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

function Invites({ orgId, myRole }: { orgId: string; myRole: Role }) {
  // While a message is still going out, look again every few seconds, so "Sending…" turns into "Sent" or
  // "Failed" without a reload. It gives up after a minute.
  const since = useRef(0);
  const { invites } = useApi(Q.invites(orgId), {
    refetchInterval: (query) => {
      const sending = query.state.data?.invites.some(
        (invite) =>
          invite.status === "pending" && invite.emailStatus === "queued",
      );
      if (!sending) {
        since.current = 0;
        return false;
      }
      since.current ||= Date.now();
      return Date.now() - since.current < 60_000 ? 3000 : false;
    },
  });
  return <InvitePanel orgId={orgId} invites={invites} myRole={myRole} />;
}

export function MembersView({ orgId }: { orgId: string }) {
  const { me, org } = useOrg(orgId);
  const manages = atLeast(org.role, "admin");
  const { members } = useApi(Q.members(org.id));

  return (
    <>
      <PageHeader
        title="Members"
        description="Viewers can watch sessions. Members work with them. Admins manage projects, keys and people. Owners can also make other owners."
      />
      <Section flush title={`People (${members.length})`}>
        <MembersTable
          orgId={org.id}
          members={members}
          myId={me.user.id}
          myRole={org.role}
        />
      </Section>
      {manages && (
        <Section
          title="Invite someone"
          description="Showbug emails the invitation. If it does not arrive, copy the link and send it yourself; only the invited address can use it."
        >
          <Suspense fallback={<ListSkeleton rows={2} />}>
            <Invites orgId={org.id} myRole={org.role} />
          </Suspense>
        </Section>
      )}
    </>
  );
}
