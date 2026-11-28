import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { PageHeader, PageSkeleton, Section } from "@/components/app/bits";
import { LocalTime } from "@/components/app/local-time";
import { RetryTicket } from "@/components/app/retry-ticket";
import { SessionPlayback } from "@/components/session-playback";
import { normalizeSteps } from "@/components/session-playback/timeline";
import { Badge } from "@/components/ui/badge";
import { atLeast, type SessionDetail } from "@/lib/platform";
import { orgContext } from "@/lib/server/data";
import { load, seg } from "@/lib/server/session";

export const metadata: Metadata = { title: "Session" };

type Props = PageProps<"/dashboard/[orgId]/sessions/[sessionId]">;

async function SessionView({ params }: Props) {
  const { orgId, sessionId } = await params;
  const { org } = await orgContext(orgId);
  const session = await load<SessionDetail>(
    `/orgs/${seg(org.id)}/sessions/${seg(sessionId)}`,
  );
  const steps = normalizeSteps(session.reproSteps);
  // Replay data comes through this site, which adds the signed-in user's credentials server-side.
  const bff = `/api/bff/orgs/${seg(org.id)}/sessions/${seg(session.id)}`;
  const reporter = session.endUser;

  return (
    <>
      <Link
        href={`/dashboard/${org.id}/sessions`}
        className="text-sm text-muted-foreground underline underline-offset-2"
      >
        ← Sessions
      </Link>
      <PageHeader
        title={session.summary || "Recorded session"}
        description={session.url || undefined}
      >
        <Badge variant={session.status === "ended" ? "default" : "secondary"}>
          {session.status}
        </Badge>
      </PageHeader>

      <dl className="grid gap-x-8 gap-y-3 rounded-xl border border-border bg-card p-5 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-muted-foreground">Started</dt>
          <dd>
            <LocalTime iso={session.startedAt} />
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Ended</dt>
          <dd>
            {session.endedAt ? <LocalTime iso={session.endedAt} /> : "Not yet"}
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Reporter</dt>
          <dd>
            {reporter?.userId ?? "Anonymous"}
            {reporter?.accountId && ` · account ${reporter.accountId}`}
            {reporter?.plan && ` · ${reporter.plan}`}
          </dd>
        </div>
        <div className="min-w-0">
          <dt className="text-muted-foreground">Browser</dt>
          <dd className="truncate" title={session.userAgent}>
            {session.userAgent || "Unknown"}
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Session ID</dt>
          <dd>
            <code className="sb-code">{session.id}</code>
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Stored</dt>
          <dd>
            {session.mediaChunks} video chunks, {session.replaySegments} replay
            segments
          </dd>
        </div>
      </dl>

      {(session.ticketUrl || session.ticketStatus || steps.length > 0) && (
        <Section
          title="Ticket"
          action={
            session.ticketStatus && (
              <Badge variant="secondary">{session.ticketStatus}</Badge>
            )
          }
        >
          <div className="space-y-3 text-sm">
            {session.ticketStatus === "failed" && session.ticketError && (
              <p className="text-destructive">{session.ticketError}</p>
            )}
            {session.ticketStatus === "skipped" && (
              <p className="text-muted-foreground">
                No issue tracker is connected, so no ticket was created.
              </p>
            )}
            {(session.ticketStatus === "failed" ||
              session.ticketStatus === "skipped") &&
              atLeast(org.role, "admin") && (
                <RetryTicket orgId={org.id} sessionId={session.id} />
              )}
            {session.ticketUrl && (
              <a
                className="underline underline-offset-2"
                href={session.ticketUrl}
                target="_blank"
                rel="noreferrer noopener"
              >
                {session.ticketUrl}
              </a>
            )}
            {steps.length > 0 && (
              <div>
                <p className="mb-1 font-medium">Steps to reproduce</p>
                <ol className="list-decimal space-y-1 pl-5">
                  {steps.map((step, i) => (
                    <li key={i}>{step}</li>
                  ))}
                </ol>
              </div>
            )}
          </div>
        </Section>
      )}

      <SessionPlayback
        key={session.id}
        sessionId={session.id}
        startedAt={session.startedAt}
        eventsUrl={`${bff}/events`}
        mediaUrl={session.mediaChunks > 0 ? `${bff}/media` : null}
        transcript={session.transcript}
        context={session.context}
      />

      <details className="rounded-xl border border-border bg-card">
        <summary className="cursor-pointer px-5 py-4 text-base font-semibold">
          Raw page context and model usage
        </summary>
        <div className="space-y-4 border-t border-border p-5">
          <pre className="sb-code max-h-96 overflow-auto rounded-lg bg-muted p-3">
            {JSON.stringify(session.context, null, 2) ?? "none"}
          </pre>
          <pre className="sb-code max-h-60 overflow-auto rounded-lg bg-muted p-3">
            {JSON.stringify(session.usage, null, 2) ?? "none"}
          </pre>
        </div>
      </details>
    </>
  );
}

export default function SessionPage(props: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <SessionView {...props} />
    </Suspense>
  );
}
