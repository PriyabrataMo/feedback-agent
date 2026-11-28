"use client";

import { Suspense } from "react";
import Link from "next/link";
import {
  ListSkeleton,
  PageHeader,
  Section,
  StatusDot,
} from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import { DeleteProject } from "@/components/app/project-delete";
import {
  InstallSnippets,
  KeysPanel,
  PauseProject,
  ProjectSettings,
} from "@/components/app/project-panels";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q, seg } from "@/lib/query/queries";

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
  const { keys } = useApi(Q.keys(org.id, projectId));
  const canEdit = atLeast(org.role, "admin");
  const activeKey = keys.find((key) => key.status === "active");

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
        <LinkButton
          variant="default"
          href={`/dashboard/${org.id}/sessions?project=${seg(project.id)}`}
        >
          View sessions
        </LinkButton>
      </PageHeader>

      <Section
        title="Install"
        description={
          <>
            Paste this on every page where people should be able to report a
            problem. It adds a “Report a problem” button; nothing is recorded
            until someone clicks it and agrees to share their tab.{" "}
            <Link
              href="/docs"
              className="font-medium text-primary underline-offset-2 hover:underline"
            >
              Full guide
            </Link>
          </>
        }
      >
        {activeKey ? (
          <InstallSnippets
            loaderUrl={`${origin}/sdk/loader.js`}
            apiUrl={apiUrl}
            publicKey={activeKey.publicKey}
          />
        ) : (
          <p className="text-base text-muted-foreground">
            This project has no active key. Create one below to get the snippet.
          </p>
        )}
      </Section>

      <Section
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

      {atLeast(org.role, "owner") && (
        <Section title="Delete project" className="border-destructive/40">
          <Suspense fallback={<ListSkeleton rows={2} />}>
            <DeleteProject orgId={org.id} project={project} />
          </Suspense>
        </Section>
      )}
    </>
  );
}
