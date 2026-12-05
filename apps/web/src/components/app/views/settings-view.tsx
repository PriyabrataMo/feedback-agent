"use client";

import { Suspense, useState } from "react";
import { ScrollText } from "lucide-react";
import {
  EmptyState,
  ListSkeleton,
  PageHeader,
  Section,
} from "@/components/app/bits";
import { CopyButton } from "@/components/app/copy";
import { LinkButton } from "@/components/app/link-button";
import { LocalTime } from "@/components/app/local-time";
import { DeleteOrg, RetentionSetting } from "@/components/app/org-lifecycle";
import { LeaveOrg, RenameOrg } from "@/components/app/org-settings";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { actorLabel, describeAction } from "@/lib/audit-text";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg, useProjects } from "@/lib/query/hooks";
import { Q } from "@/lib/query/queries";

const PAGE = 20;

/** One target of an event, by name where the dashboard knows it, else its id with a button to copy it. */
function Target({
  field,
  value,
  names,
}: {
  field: string;
  value: string;
  names: { projects: Map<string, string>; people: Map<string, string> };
}) {
  const name =
    field === "project_id"
      ? names.projects.get(value)
      : field === "user_id"
        ? (names.people.get(value) ?? "Former member")
        : field === "kind"
          ? value
          : undefined;
  if (name)
    return (
      <span className="max-w-full truncate" title={`${name} (${value})`}>
        {name}
      </span>
    );
  return (
    <span className="inline-flex max-w-full min-w-0 items-center gap-1">
      <code className="sb-code min-w-0 truncate" title={value}>
        {value.length > 14 ? `${value.slice(0, 12)}…` : value}
      </code>
      <CopyButton
        value={value}
        label={`Copy ${field.replace(/_/g, " ")}`}
        iconOnly
      />
    </span>
  );
}

function AuditLog({ orgId }: { orgId: string }) {
  const { events } = useApi(Q.audit(orgId));
  const { members } = useApi(Q.members(orgId));
  const projects = useProjects(orgId);
  const [shown, setShown] = useState(PAGE);
  // The log stores ids; show the person and the project where they still exist.
  const names = {
    people: new Map(members.map((m) => [m.userId, m.name || m.email])),
    projects: new Map(projects.map((p) => [p.id, p.name])),
  };

  return (
    <Section
      flush
      title="Audit log"
      description="Who changed what in this organisation, newest first."
    >
      {events.length === 0 ? (
        <div className="p-5">
          <EmptyState
            icon={<ScrollText />}
            title="Nothing recorded yet."
            body="Changes to this organisation show up here as they happen."
          />
        </div>
      ) : (
        <>
          <Table label="Audit log">
            <TableHeader>
              <TableRow>
                <TableHead className="pl-5">When</TableHead>
                <TableHead>Who</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Target</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {events.slice(0, shown).map((event) => {
                const who = actorLabel(event.actor, names.people);
                return (
                  <TableRow key={event.id} className="h-[35px]">
                    <TableCell className="pl-5">
                      <LocalTime iso={event.at} />
                    </TableCell>
                    <TableCell className="max-w-40 truncate" title={who}>
                      {who}
                    </TableCell>
                    <TableCell>
                      {describeAction(event.action)}{" "}
                      {/* Below 1280 px the description says it; the raw name gives Target the room. */}
                      <code className="sb-code text-muted-foreground max-xl:hidden">
                        {event.action}
                      </code>
                    </TableCell>
                    {/* Takes what the other columns leave; a long project or person name truncates in it. */}
                    <TableCell className="w-full max-w-0 pr-5">
                      {event.target ? (
                        <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                          {Object.entries(event.target).map(
                            ([field, value]) => (
                              <Target
                                key={field}
                                field={field}
                                value={String(value)}
                                names={names}
                              />
                            ),
                          )}
                        </span>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          <div className="flex items-center justify-between gap-3 border-t border-border px-5 py-3">
            <p className="text-sm text-muted-foreground" aria-live="polite">
              {Math.min(shown, events.length)} of {events.length}
            </p>
            {shown < events.length && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => setShown(shown + PAGE)}
              >
                Show more
              </Button>
            )}
          </div>
        </>
      )}
    </Section>
  );
}

export function SettingsView({ orgId }: { orgId: string }) {
  const { me, org } = useOrg(orgId);
  const admin = atLeast(org.role, "admin");
  const owner = atLeast(org.role, "owner");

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
          title="Data retention"
          description="How long sessions are kept. Older sessions are deleted automatically, with their recording, replay, transcript, summary and delivery log. Tickets already created in Linear or GitHub stay where they are."
        >
          <Suspense fallback={<ListSkeleton rows={2} />}>
            <RetentionSetting orgId={org.id} canChange={owner} />
          </Suspense>
        </Section>
      )}

      {admin && (
        <Section
          title="Plan and usage"
          description="Your plan, this month's reports, voice minutes and storage, and each project's share."
        >
          <LinkButton
            variant="outline"
            href={`/dashboard/${org.id}/settings/usage`}
          >
            View usage
          </LinkButton>
        </Section>
      )}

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

      <Section
        title="Notifications"
        description="The emails you get about new reports, failing integrations and mentions."
      >
        <LinkButton
          variant="outline"
          href={`/dashboard/${org.id}/settings/notifications`}
        >
          Choose emails
        </LinkButton>
      </Section>

      <Section
        title="Integrations"
        description="Connect Linear and GitHub once for the organisation; each project chooses where its reports go."
      >
        <LinkButton
          variant="outline"
          href={`/dashboard/${org.id}/settings/integrations`}
        >
          {admin ? "Manage connections" : "View connections"}
        </LinkButton>
      </Section>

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

      {owner && (
        <Section title="Delete organisation" className="border-destructive/40">
          <Suspense fallback={<ListSkeleton rows={2} />}>
            <DeleteOrg orgId={org.id} name={org.name} slug={org.slug} />
          </Suspense>
        </Section>
      )}
    </>
  );
}
