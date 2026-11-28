import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import {
  PageHeader,
  PageSkeleton,
  Section,
  StatusDot,
} from "@/components/app/bits";
import { LinkButton } from "@/components/app/link-button";
import {
  InstallSnippets,
  KeysPanel,
  PauseProject,
  ProjectSettings,
} from "@/components/app/project-panels";
import { atLeast, type Project, type ProjectKey } from "@/lib/platform";
import { orgContext, publicApiUrl, publicOrigin } from "@/lib/server/data";
import { load, seg } from "@/lib/server/session";

export const metadata: Metadata = { title: "Project" };

type Params = PageProps<"/dashboard/[orgId]/projects/[projectId]">["params"];

async function ProjectView({ params }: { params: Params }) {
  const { orgId, projectId } = await params;
  const { org } = await orgContext(orgId);
  const base = `/orgs/${seg(org.id)}/projects/${seg(projectId)}`;
  const [project, { keys }, origin] = await Promise.all([
    load<Project>(base),
    load<{ keys: ProjectKey[] }>(`${base}/keys`),
    publicOrigin(),
  ]);
  const canEdit = atLeast(org.role, "admin");
  const activeKey = keys.find((key) => key.status === "active");

  return (
    <>
      <Link
        href={`/dashboard/${org.id}`}
        className="text-sm text-muted-foreground underline underline-offset-2"
      >
        ← Projects
      </Link>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            {project.name}
            <StatusDot status={project.status} />
          </span>
        }
        description={`Project ID ${project.id}`}
      >
        <LinkButton
          variant="outline"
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
            <Link href="/docs" className="underline underline-offset-2">
              Full guide
            </Link>
          </>
        }
      >
        {activeKey ? (
          <InstallSnippets
            loaderUrl={`${origin}/sdk/loader.js`}
            apiUrl={publicApiUrl()}
            publicKey={activeKey.publicKey}
          />
        ) : (
          <p className="text-sm text-muted-foreground">
            This project has no active key. Create one below to get the snippet.
          </p>
        )}
      </Section>

      <Section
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
    </>
  );
}

export default function ProjectPage({
  params,
}: PageProps<"/dashboard/[orgId]/projects/[projectId]">) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <ProjectView params={params} />
    </Suspense>
  );
}
