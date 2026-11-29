"use client";

import Link from "next/link";
import { PageHeader, Section, StatusDot } from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import { RelativeTime } from "@/components/app/relative-time";
import {
  InstallSnippets,
  KeysPanel,
  PauseProject,
  ProjectSettings,
} from "@/components/app/project-panels";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q, seg } from "@/lib/query/queries";

const link = "font-medium text-primary underline-offset-2 hover:underline";

export function ProjectView({
  orgId,
  projectId,
  origin,
  apiUrl,
}: {
  orgId: string;
  projectId: string;
  /** Where this dashboard is served from: the origin customers load the SDK from. */
  origin: string;
  /** The API origin the SDK talks to from a customer's page. */
  apiUrl: string;
}) {
  const { org } = useOrg(orgId);
  const project = useApi(Q.project(org.id, projectId));
  const { keys } = useApi(Q.keys(org.id, projectId), {
    // Until a page with the snippet starts its first report, ask every few seconds so the status below moves.
    refetchInterval: (query) =>
      query.state.data?.keys.some((key) => key.lastUsedAt) ? false : 3_000,
  });
  const canEdit = atLeast(org.role, "admin");
  const activeKey = keys.find((key) => key.status === "active");
  const lastUsed = keys
    .map((key) => key.lastUsedAt)
    .filter((at): at is string => !!at)
    .sort()
    .at(-1);
  const sessions = `/dashboard/${org.id}/sessions?project=${seg(project.id)}`;

  return (
    <>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            {project.name}
            <StatusDot status={project.status} />
          </span>
        }
        description={
          <>
            Project ID <code className="sb-code">{project.id}</code>
          </>
        }
      >
        <LinkButton
          variant="outline"
          href={`/dashboard/${org.id}/projects/${seg(project.id)}/integrations`}
        >
          Integrations
        </LinkButton>
        <LinkButton variant="default" href={sessions}>
          View sessions
        </LinkButton>
      </PageHeader>

      <Section
        id="install"
        title="Install"
        description={
          <>
            Paste this on every page where people should be able to report a
            problem. It adds a “Report a problem” button; nothing is recorded
            until someone clicks it and agrees to share their tab. The page’s
            origin must be one of the allowed origins under Settings.{" "}
            <Link href="/docs/install" className={link}>
              Full guide
            </Link>
          </>
        }
      >
        {activeKey ? (
          <div className="space-y-4">
            <InstallSnippets
              loaderUrl={`${origin}/sdk/loader.js`}
              apiUrl={apiUrl}
              publicKey={activeKey.publicKey}
            />
            {lastUsed ? (
              <p className="text-body text-muted-foreground">
                Receiving reports: the last one started{" "}
                <RelativeTime iso={lastUsed} />.{" "}
                <Link href={sessions} className={link}>
                  See its sessions
                </Link>
              </p>
            ) : project.allowedOrigins.length === 0 ? (
              <p className="rounded-md bg-lz-yellow px-3 py-2 text-body text-lz-yellow-fg">
                No site may send reports yet. Add your site’s origin under
                Settings below, or the widget is refused.
              </p>
            ) : (
              <p className="flex items-center gap-2 text-body font-medium">
                <span
                  aria-hidden="true"
                  className="size-2 shrink-0 rounded-full bg-lz-blue-fg motion-safe:animate-pulse"
                />
                Waiting for the first report. Open a page with the snippet,
                click Report a problem and record a few seconds.
              </p>
            )}
          </div>
        ) : (
          <p className="text-base text-muted-foreground">
            This project has no active key. Create one below to get the snippet.
          </p>
        )}
      </Section>

      <Section
        id="keys"
        flush
        title="Keys"
        description="Public keys identify this project from the browser. They are safe to ship in your HTML: a key only works from the allowed origins below."
      >
        <KeysPanel
          orgId={org.id}
          projectId={project.id}
          keys={keys}
          canEdit={canEdit}
        />
      </Section>

      <Section
        id="settings"
        title="Settings"
        description="Where the widget may run and how much it may be used."
      >
        <ProjectSettings
          key={project.updatedAt ?? project.createdAt}
          orgId={org.id}
          project={project}
          canEdit={canEdit}
        />
      </Section>

      {canEdit && (
        <Section
          title={
            project.status === "active" ? "Pause project" : "Project paused"
          }
          description={
            project.status === "active"
              ? "Stop accepting new reports without removing the snippet from your site."
              : "The widget is refusing new reports. Resume to accept them again."
          }
        >
          <PauseProject orgId={org.id} project={project} />
        </Section>
      )}
    </>
  );
}
