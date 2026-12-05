"use client";

import Link from "next/link";
import { Suspense, useSyncExternalStore } from "react";
import { Check } from "lucide-react";
import { cn } from "@/lib/cn";
import { CodeBlock } from "@/components/app/copy";
import { LinkButton } from "@/components/app/link-button";
import { useHydrated } from "@/components/app/until-hydrated";
import { NewProjectDialog } from "@/components/app/project-panels";
import { Button } from "@/components/ui/button";
import { atLeast, type Project } from "@/lib/platform";
import { useApi, useOrg, useProjects } from "@/lib/query/hooks";
import { Q, seg } from "@/lib/query/queries";
import { snippets } from "@/lib/snippets";

/** How often the list asks for new sessions while it waits for the first report. */
const POLL_MS = 3_000;

const hiddenKey = (orgId: string) => `showbug:setup-hidden:${orgId}`;
const HIDE_EVENT = "showbug:setup-hidden";

function subscribe(onChange: () => void) {
  window.addEventListener("storage", onChange);
  window.addEventListener(HIDE_EVENT, onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(HIDE_EVENT, onChange);
  };
}

/** Whether this browser hid the checklist for this organisation. The server renders it shown. */
function useHidden(orgId: string): [boolean, () => void] {
  const hidden = useSyncExternalStore(
    subscribe,
    () => localStorage.getItem(hiddenKey(orgId)) === "1",
    () => false,
  );
  const hide = () => {
    localStorage.setItem(hiddenKey(orgId), "1");
    window.dispatchEvent(new Event(HIDE_EVENT));
  };
  return [hidden, hide];
}

/** Whether the checklist is on the page: for those who can do its steps, until they hide it. */
export function useSetupShown(orgId: string): boolean {
  const { org } = useOrg(orgId);
  const [hidden] = useHidden(orgId);
  return atLeast(org.role, "admin") && !hidden;
}

type Urls = { origin: string; apiUrl: string };

function Step({
  n,
  title,
  done,
  current,
  children,
}: {
  n: number;
  title: string;
  done: boolean;
  current: boolean;
  children?: React.ReactNode;
}) {
  return (
    <li
      className="flex gap-3 px-5 py-4"
      aria-current={current ? "step" : undefined}
    >
      <span
        aria-hidden="true"
        className={cn(
          "grid size-7 shrink-0 place-items-center rounded-full text-sm font-semibold",
          done
            ? "bg-lz-green text-lz-green-fg"
            : current
              ? "bg-primary text-primary-foreground"
              : "border border-input text-muted-foreground",
        )}
      >
        {done ? <Check className="size-4" /> : n}
      </span>
      <div className="min-w-0 flex-1 space-y-2">
        <h3
          className={cn(
            "text-body-lg leading-7 font-semibold",
            !done && !current && "text-muted-foreground",
          )}
        >
          <span className="sr-only">
            {done ? "Done: " : current ? "Next: " : "Later: "}
          </span>
          {title}
        </h3>
        {children}
      </div>
    </li>
  );
}

const linkClass = "font-medium text-primary underline-offset-2 hover:underline";

/** Step 2 in full: the snippet with this project's key, and where the widget may run. */
function Snippet({
  orgId,
  project,
  urls,
}: {
  orgId: string;
  project: Project;
  urls: Urls;
}) {
  const { keys } = useApi(Q.keys(orgId, project.id));
  const key = keys.find((k) => k.status === "active");
  const page = `/dashboard/${orgId}/projects/${seg(project.id)}`;
  if (!key)
    return (
      <p className="text-body text-muted-foreground">
        {project.name} has no active key.{" "}
        <Link href={`${page}#keys`} className={linkClass}>
          Create one
        </Link>{" "}
        to get the snippet.
      </p>
    );
  return (
    <div className="space-y-3">
      <p className="text-body text-muted-foreground">
        Paste this before <code className="sb-code">&lt;/body&gt;</code> on
        every page where people should be able to report a problem. Using
        Next.js or React?{" "}
        <Link href={`${page}#install`} className={linkClass}>
          Get that snippet
        </Link>
        .
      </p>
      <CodeBlock
        code={
          snippets(`${urls.origin}/sdk/loader.js`, urls.apiUrl, key.publicKey)
            .html
        }
      />
      {project.allowedOrigins.length === 0 ? (
        <p className="rounded-md bg-lz-yellow px-3 py-2 text-body text-lz-yellow-fg">
          No site may send reports yet.{" "}
          <Link
            href={`${page}#settings`}
            className="font-semibold underline underline-offset-2"
          >
            Add your site’s origin
          </Link>{" "}
          (such as https://app.example.com), or the widget is refused.
        </p>
      ) : (
        <p className="text-body text-muted-foreground">
          Reports are accepted from{" "}
          {project.allowedOrigins.map((o, i) => (
            <span key={o}>
              {i > 0 && ", "}
              <code className="sb-code">{o}</code>
            </span>
          ))}
          .{" "}
          <Link href={`${page}#settings`} className={linkClass}>
            Change
          </Link>
        </p>
      )}
    </div>
  );
}

function Waiting({ children }: { children: React.ReactNode }) {
  return (
    <p className="flex items-center gap-2 text-body font-medium">
      <span
        aria-hidden="true"
        className="size-2 shrink-0 rounded-full bg-lz-blue-fg motion-safe:animate-pulse"
      />
      {children}
    </p>
  );
}

const SnippetSkeleton = () => (
  <div
    aria-busy="true"
    aria-label="Loading"
    className="h-40 animate-pulse rounded-card bg-muted"
  />
);

function Checklist({ orgId, urls }: { orgId: string; urls: Urls }) {
  const projects = useProjects(orgId);
  const hydrated = useHydrated();
  const [, hide] = useHidden(orgId);
  const { connections } = useApi(Q.connections(orgId));
  const project = projects[0];

  const { sessions } = useApi(Q.sessions(orgId), {
    // Ask again while a project waits for its first finished report; stop once it has one.
    refetchInterval: (query) =>
      project && !query.state.data?.sessions.some((s) => s.status === "ended")
        ? POLL_MS
        : false,
  });

  const recording = sessions.find((s) => s.status === "active");
  const ended = sessions.find((s) => s.status === "ended");
  const issue = sessions.find((s) => s.ticketStatus === "created");
  const used = connections.find((c) => (c.usedBy?.length ?? 0) > 0);
  const tracker = used?.usedBy?.[0];

  const done = [!!project, sessions.length > 0, !!ended, !!used];
  const count = done.filter(Boolean).length;
  const current = done.indexOf(false);
  const dash = `/dashboard/${orgId}`;
  const integrations = project
    ? `${dash}/projects/${seg(project.id)}/integrations`
    : dash;

  if (current === -1)
    return (
      <section
        aria-labelledby="setup-title"
        className="flex flex-wrap items-center justify-between gap-3 rounded-card border border-border bg-card px-5 py-4"
      >
        <div className="flex min-w-0 items-start gap-3">
          <span
            aria-hidden="true"
            className="grid size-7 shrink-0 place-items-center rounded-full bg-lz-green text-lz-green-fg"
          >
            <Check className="size-4" />
          </span>
          <div className="min-w-0">
            <h2 id="setup-title" className="text-title font-semibold">
              You’re set up
            </h2>
            <p className="text-body text-muted-foreground">
              Reports from {tracker?.projectName ?? "your site"} now become{" "}
              {used?.kind === "github" ? "GitHub issues" : "Linear issues"}.{" "}
              {issue?.ticketUrl ? (
                <a
                  href={issue.ticketUrl}
                  target="_blank"
                  rel="noreferrer"
                  className={linkClass}
                >
                  Open the first issue
                </a>
              ) : (
                "The next finished report is the first one."
              )}
            </p>
          </div>
        </div>
        <Button variant="outline" onClick={hide}>
          Dismiss
        </Button>
      </section>
    );

  return (
    <section
      aria-labelledby="setup-title"
      className="rounded-card border border-border bg-card text-card-foreground"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-5 py-4">
        <div className="min-w-0 space-y-1">
          <h2 id="setup-title" className="text-title font-semibold">
            Get your first report into Linear or GitHub
          </h2>
          <p role="status" className="text-body text-muted-foreground">
            {count} of 4 steps done
          </p>
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={hide}
          aria-label="Hide the setup checklist"
        >
          Hide
        </Button>
      </div>
      <div
        aria-hidden="true"
        className="h-1 bg-muted"
        // A plain bar: the count above says the same in words.
      >
        <div
          className="h-full bg-primary transition-[width] motion-reduce:transition-none"
          style={{ width: `${(count / 4) * 100}%` }}
        />
      </div>
      <ol className="divide-y divide-border">
        <Step
          n={1}
          title="Create a project"
          done={done[0]!}
          current={current === 0}
        >
          {project ? (
            <p className="text-body text-muted-foreground">
              <Link
                href={`${dash}/projects/${seg(project.id)}`}
                className={linkClass}
              >
                {project.name}
              </Link>{" "}
              has its own key and allowed origins.
            </p>
          ) : (
            <>
              <p className="text-body text-muted-foreground">
                One project per product. Give it the origins your site is served
                from, such as https://app.example.com or http://localhost:3000.
              </p>
              <NewProjectDialog orgId={orgId} primary />
            </>
          )}
        </Step>
        <Step
          n={2}
          title="Add the snippet to your site"
          done={done[1]!}
          current={current === 1}
        >
          {project && current === 1 && (
            <>
              {/* The project's keys are not sent with the page, so they are read from the browser. */}
              {hydrated ? (
                <Suspense fallback={<SnippetSkeleton />}>
                  <Snippet orgId={orgId} project={project} urls={urls} />
                </Suspense>
              ) : (
                <SnippetSkeleton />
              )}
              <Waiting>
                Waiting for your site. This ticks itself off when a page with
                the snippet starts its first report.
              </Waiting>
            </>
          )}
          {done[1] && (
            <p className="text-body text-muted-foreground">
              Your site reached Showbug.
            </p>
          )}
        </Step>
        <Step
          n={3}
          title="Send a test report"
          done={done[2]!}
          current={current === 2}
        >
          {ended ? (
            <p className="text-body text-muted-foreground">
              <Link
                href={`${dash}/sessions/${seg(ended.id)}`}
                className={linkClass}
              >
                Watch your first report
              </Link>{" "}
              to see what your team will get.
            </p>
          ) : current === 2 || current === 1 ? (
            <>
              <p className="text-body text-muted-foreground">
                Open your site, click <strong>Report a problem</strong>, record
                a few seconds and press <strong>Done</strong>.
              </p>
              {recording && (
                <Waiting>
                  A report is recording. Press Done to finish it.
                </Waiting>
              )}
            </>
          ) : null}
        </Step>
        <Step
          n={4}
          title="Send reports to Linear or GitHub"
          done={done[3]!}
          current={current === 3}
        >
          {used ? (
            <p className="text-body text-muted-foreground">
              {tracker?.projectName}’s reports go to{" "}
              {used.account.name ??
                (used.kind === "github" ? "GitHub" : "Linear")}
              .
            </p>
          ) : project ? (
            <>
              <p className="text-body text-muted-foreground">
                {connections.length > 0
                  ? `${connections[0]!.account.name ?? "Your connection"} is connected. Choose the team or repository ${project.name}’s reports go to.`
                  : "Each finished report becomes an issue, with the replay, transcript and console errors attached."}
              </p>
              <LinkButton
                href={integrations}
                variant={current === 3 ? "default" : "outline"}
              >
                {connections.length > 0
                  ? "Choose where reports go"
                  : "Connect Linear or GitHub"}
              </LinkButton>
            </>
          ) : null}
        </Step>
      </ol>
    </section>
  );
}

/**
 * The org home's getting-started list: create a project, add the snippet, send a test report, connect a tracker.
 * Each step ticks itself off from what the API says; while it waits for the first report it asks every few seconds.
 */
export function GettingStarted({ orgId, urls }: { orgId: string; urls: Urls }) {
  return useSetupShown(orgId) ? <Checklist orgId={orgId} urls={urls} /> : null;
}
