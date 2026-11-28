import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { cn } from "cn";
import { EmptyState, PageHeader, PageSkeleton } from "@/components/app/bits";
import { LocalTime } from "@/components/app/local-time";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Project, Session } from "@/lib/platform";
import { orgContext } from "@/lib/server/data";
import { load, seg } from "@/lib/server/session";

export const metadata: Metadata = { title: "Sessions" };

type Props = PageProps<"/dashboard/[orgId]/sessions">;

async function Sessions({ params, searchParams }: Props) {
  const [{ orgId }, query] = await Promise.all([params, searchParams]);
  const { org } = await orgContext(orgId);
  const { projects } = await load<{ projects: Project[] }>(
    `/orgs/${seg(org.id)}/projects`,
  );
  // Only a project of this org is passed on; anything else shows every project.
  const picked = projects.find((project) => project.id === query.project);
  const { sessions } = await load<{ sessions: Session[] }>(
    `/orgs/${seg(org.id)}/sessions${picked ? `?project=${seg(picked.id)}` : ""}`,
  );
  const nameOf = new Map(projects.map((project) => [project.id, project.name]));
  const base = `/dashboard/${org.id}/sessions`;
  const chip = (active: boolean) =>
    cn(
      "rounded-full border px-3 py-1 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50",
      active
        ? "border-foreground bg-primary text-primary-foreground"
        : "border-border text-muted-foreground hover:text-foreground",
    );

  return (
    <>
      <PageHeader
        title="Sessions"
        description="Every report your users recorded: the replay, what they said and what the page was doing."
      />
      {projects.length > 1 && (
        <nav aria-label="Filter by project" className="flex flex-wrap gap-2">
          <Link
            href={base}
            className={chip(!picked)}
            aria-current={!picked ? "true" : undefined}
          >
            All projects
          </Link>
          {projects.map((project) => (
            <Link
              key={project.id}
              href={`${base}?project=${seg(project.id)}`}
              className={chip(picked?.id === project.id)}
              aria-current={picked?.id === project.id ? "true" : undefined}
            >
              {project.name}
            </Link>
          ))}
        </nav>
      )}
      {sessions.length === 0 ? (
        <EmptyState
          title="No sessions yet"
          body={
            projects.length === 0
              ? "Create a project and add the snippet to your site. Reports show up here as soon as someone records one."
              : "Reports show up here as soon as someone clicks “Report a problem” on a page with your snippet."
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-xl border border-border bg-card">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Started</TableHead>
                <TableHead>Page</TableHead>
                <TableHead>Project</TableHead>
                <TableHead>Reporter</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {sessions.map((session) => (
                <TableRow key={session.id}>
                  <TableCell>
                    <Link
                      className="font-medium underline underline-offset-2"
                      href={`${base}/${session.id}`}
                    >
                      <LocalTime iso={session.startedAt} />
                    </Link>
                  </TableCell>
                  <TableCell className="max-w-64 truncate">
                    {session.summary || session.url || "—"}
                  </TableCell>
                  <TableCell>
                    {nameOf.get(session.projectId) ?? session.projectId}
                  </TableCell>
                  <TableCell className="text-muted-foreground">
                    {session.endUser?.userId ?? "Anonymous"}
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant={
                        session.status === "ended" ? "default" : "secondary"
                      }
                    >
                      {session.status}
                    </Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  );
}

export default function SessionsPage(props: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <Sessions {...props} />
    </Suspense>
  );
}
