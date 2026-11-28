import type { Metadata } from "next";
import { Suspense } from "react";
import { ExternalLink } from "lucide-react";
import {
  PageHeader,
  PageSkeleton,
  Section,
  SessionStatus,
  TicketStatus,
  duration,
} from "@/components/app/bits";
import { LocalTime } from "@/components/app/local-time";
import { RetryTicket } from "@/components/app/retry-ticket";
import { SessionPlayback } from "@/components/session-playback";
import { normalizeSteps } from "@/components/session-playback/timeline";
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

  const time = duration(session.startedAt, session.endedAt);

  return (
    <>
      <PageHeader
        title={session.summary || "Recorded session"}
        description={
          session.url ? (
            <span className="break-all">{session.url}</span>
          ) : undefined
        }
      >
        <SessionStatus status={session.status} />
      </PageHeader>

      <div className="grid items-start gap-6 2xl:grid-cols-[minmax(0,1fr)_20rem]">
        <aside className="grid items-start gap-6 lg:grid-cols-[20rem_minmax(0,1fr)] 2xl:sticky 2xl:top-20 2xl:col-start-2 2xl:row-start-1 2xl:grid-cols-1">
          <Section
            title="Ticket"
            action={
              session.status !== "active" && (
                <TicketStatus status={session.ticketStatus} />
              )
            }
          >
            <div className="space-y-3 text-[0.9375rem]">
              {session.ticketUrl ? (
                <a
                  className="inline-flex items-center gap-1.5 font-semibold text-primary hover:underline"
                  href={session.ticketUrl}
                  target="_blank"
                  rel="noreferrer noopener"
                >
                  Open ticket
                  <ExternalLink aria-hidden="true" className="size-4" />
                  <span className="sr-only">(opens in a new tab)</span>
                </a>
              ) : session.ticketStatus === "failed" ? (
                <p className="text-destructive">
                  {session.ticketError || "The ticket could not be created."}
                </p>
              ) : session.ticketStatus === "skipped" ? (
                <p className="text-muted-foreground">
                  No issue tracker is connected, so no ticket was created.
                </p>
              ) : (
                <p className="text-muted-foreground">
                  {session.status === "active"
                    ? "A ticket is drafted when the recording ends."
                    : "The ticket is being drafted."}
                </p>
              )}
              {(session.ticketStatus === "failed" ||
                session.ticketStatus === "skipped") &&
                atLeast(org.role, "admin") && (
                  <RetryTicket orgId={org.id} sessionId={session.id} />
                )}
            </div>
          </Section>

          <Section title="Details">
            <dl className="grid gap-4 text-[0.9375rem] sm:grid-cols-2 2xl:grid-cols-1">
              <Detail label="Reporter">
                {reporter?.userId ?? "Anonymous"}
                {reporter?.accountId && (
                  <span className="block text-sm text-muted-foreground">
                    Account {reporter.accountId}
                    {reporter.plan && ` · ${reporter.plan}`}
                  </span>
                )}
              </Detail>
              <Detail label="Created">
                <LocalTime iso={session.startedAt} />
              </Detail>
              <Detail label="Ended">
                {session.endedAt ? (
                  <LocalTime iso={session.endedAt} />
                ) : (
                  "Still recording"
                )}
              </Detail>
              {time && <Detail label="Duration">{time}</Detail>}
              <Detail label="Browser">
                <span
                  className="line-clamp-3 break-words"
                  title={session.userAgent}
                >
                  {session.userAgent || "Unknown"}
                </span>
              </Detail>
              <Detail label="Stored">
                {session.mediaChunks} video chunks, {session.replaySegments}{" "}
                replay segments
              </Detail>
              <Detail label="Session ID">
                <code className="sb-code break-all">{session.id}</code>
              </Detail>
            </dl>
          </Section>
        </aside>
        <div className="min-w-0 space-y-6 2xl:col-start-1 2xl:row-start-1">
          {steps.length > 0 && (
            <Section title="Steps to reproduce">
              <ol className="list-decimal space-y-1.5 pl-5 text-base">
                {steps.map((step, i) => (
                  <li key={i}>{step}</li>
                ))}
              </ol>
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

          <details className="group rounded-lg border border-border bg-card">
            <summary className="cursor-pointer rounded-lg px-5 py-4 text-lg font-semibold outline-none focus-visible:ring-2 focus-visible:ring-ring">
              Raw page context and model usage
            </summary>
            <div className="space-y-4 border-t border-border p-5">
              <pre className="sb-code max-h-96 overflow-auto rounded-md bg-muted p-3">
                {JSON.stringify(session.context, null, 2) ?? "none"}
              </pre>
              <pre className="sb-code max-h-60 overflow-auto rounded-md bg-muted p-3">
                {JSON.stringify(session.usage, null, 2) ?? "none"}
              </pre>
            </div>
          </details>
        </div>
      </div>
    </>
  );
}

function Detail({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <dt className="text-sm font-semibold text-muted-foreground">{label}</dt>
      <dd className="mt-0.5">{children}</dd>
    </div>
  );
}

export default function SessionPage(props: Props) {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <SessionView {...props} />
    </Suspense>
  );
}
