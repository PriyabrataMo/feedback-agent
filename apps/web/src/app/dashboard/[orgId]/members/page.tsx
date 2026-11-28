import type { Metadata } from "next";
import { Suspense } from "react";
import { PageHeader, PageSkeleton, Section } from "@/components/app/bits";
import { InvitePanel, MembersTable } from "@/components/app/people-panels";
import { atLeast, type Invite, type Member } from "@/lib/platform";
import { orgContext } from "@/lib/server/data";
import { load, seg } from "@/lib/server/session";

export const metadata: Metadata = { title: "Members" };

type Props = PageProps<"/dashboard/[orgId]/members">;

async function Members({ params }: Props) {
  const { orgId } = await params;
  const { me, org } = await orgContext(orgId);
  const manages = atLeast(org.role, "admin");
  const base = `/orgs/${seg(org.id)}`;
  const [{ members }, invites] = await Promise.all([
    load<{ members: Member[] }>(`${base}/members`),
    manages
      ? load<{ invites: Invite[] }>(`${base}/invites`).then((r) => r.invites)
      : Promise.resolve<Invite[]>([]),
  ]);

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
          description="Showbug does not send email yet. You create a link and send it yourself; only the invited address can use it."
        >
          <InvitePanel orgId={org.id} invites={invites} myRole={org.role} />
        </Section>
      )}
    </>
  );
}

export default function MembersPage(props: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Members {...props} />
    </Suspense>
  );
}
