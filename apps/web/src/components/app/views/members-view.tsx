"use client";

import { Suspense } from "react";
import { ListSkeleton, PageHeader, Section } from "@/components/app/bits";
import { InvitePanel, MembersTable } from "@/components/app/people-panels";
import { atLeast, type Role } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

function Invites({ orgId, myRole }: { orgId: string; myRole: Role }) {
  const { invites } = useApi(Q.invites(orgId));
  return <InvitePanel orgId={orgId} invites={invites} myRole={myRole} />;
}

function People({ orgId }: { orgId: string }) {
  const { me, org } = useOrg(orgId);
  const { members } = useApi(Q.members(orgId));
  return (
    <Section flush title={`People (${members.length})`}>
      <MembersTable
        orgId={orgId}
        members={members}
        myId={me.user.id}
        myRole={org.role}
      />
    </Section>
  );
}

function Invite({ orgId }: { orgId: string }) {
  const { org } = useOrg(orgId);
  if (!atLeast(org.role, "admin")) return null;
  return (
    <Section
      title="Invite someone"
      description="Showbug does not send email yet. You create a link and send it yourself; only the invited address can use it."
    >
      <Suspense fallback={<ListSkeleton rows={2} />}>
        <Invites orgId={orgId} myRole={org.role} />
      </Suspense>
    </Section>
  );
}

/** The title shows at once; the people and the invites fill in below it. */
export function MembersView({ orgId }: { orgId: string }) {
  return (
    <>
      <PageHeader
        title="Members"
        description="Viewers can watch sessions. Members work with them. Admins manage projects, keys and people. Owners can also make other owners."
      />
      <Suspense fallback={<ListSkeleton rows={3} />}>
        <People orgId={orgId} />
      </Suspense>
      <Suspense fallback={null}>
        <Invite orgId={orgId} />
      </Suspense>
    </>
  );
}
