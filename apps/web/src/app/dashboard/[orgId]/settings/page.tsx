import type { Metadata } from "next";
import { Suspense } from "react";
import { PageHeader, PageSkeleton, Section } from "@/components/app/bits";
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
import { atLeast, type AuditEvent, type Member } from "@/lib/platform";
import { orgContext } from "@/lib/server/data";
import { load, seg } from "@/lib/server/session";

export const metadata: Metadata = { title: "Settings" };

type Props = PageProps<"/dashboard/[orgId]/settings">;

async function Settings({ params }: Props) {
  const { orgId } = await params;
  const { me, org } = await orgContext(orgId);
  const admin = atLeast(org.role, "admin");
  const base = `/orgs/${seg(org.id)}`;
  const [events, members] = admin
    ? await Promise.all([
        load<{ events: AuditEvent[] }>(`${base}/audit`).then((r) => r.events),
        load<{ members: Member[] }>(`${base}/members`).then((r) => r.members),
      ])
    : [[], []];
  // The log stores ids; show the person where they are still a member.
  const who = new Map(members.map((m) => [m.userId, m.name || m.email]));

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

export default function SettingsPage(props: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Settings {...props} />
    </Suspense>
  );
}
