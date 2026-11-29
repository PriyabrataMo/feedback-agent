"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  ListSkeleton,
  PageHeader,
  Section,
  SessionStatus,
  TicketStatus,
  duration,
} from "@/components/app/bits";
import { CopyButton } from "@/components/app/copy";
import { DeleteSession } from "@/components/app/delete-session";
import { useDocumentTitle } from "@/components/app/document-title";
import { LinkButton } from "@/components/app/link-button";
import { LocalTime } from "@/components/app/local-time";
import { RetryTicket } from "@/components/app/retry-ticket";
import { SessionChips, SummaryCard } from "@/components/app/session-summary";
import { TriageBar } from "@/components/app/triage-bar";
import { SessionDeliveries } from "@/components/integrations/session-deliveries";
import {
  TicketLinks,
  hasTickets,
} from "@/components/integrations/ticket-links";
import { SessionComments } from "@/components/insights/session-comments";
import { SessionPlayback, type Playhead } from "@/components/session-playback";
import { normalizeSteps } from "@/components/session-playback/timeline";
import type { SessionDetail } from "@/lib/api";
import { describeBrowser } from "@/lib/browser";
import { FACET_LABEL, parseMoment, type SessionEnv } from "@/lib/insights";
import { atLeast } from "@/lib/platform";
import { useApi, useOrg } from "@/lib/query/hooks";
import { Q, seg } from "@/lib/query/queries";
import { titleOf } from "@/lib/session-text";

/** What the snippet and the server knew about where the report came from, in a fixed order. */
const ENV_ROWS: [keyof SessionEnv, string][] = [
  ["browser", FACET_LABEL.browser],
  ["os", FACET_LABEL.os],
  ["device", FACET_LABEL.device],
  ["viewport", "Viewport"],
  ["language", "Language"],
  ["release", FACET_LABEL.release],
  ["environment", FACET_LABEL.environment],
  ["host", "Host"],
  ["page", FACET_LABEL.page],
];

/** The Comments tab, bound to this session: a stable component, so the tab keeps its draft across renders. */
function useCommentsTab(orgId: string, sessionId: string) {
  return useMemo(
    () =>
      function CommentsTab(playhead: Playhead) {
        return (
          <SessionComments
            orgId={orgId}
            sessionId={sessionId}
            playhead={playhead}
          />
        );
      },
    [orgId, sessionId],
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

// The ticket status is `created` from the first issue on: another tracker can still be on its way.
const isBusy = (s: SessionDetail) =>
  s.summaryStatus === "pending" ||
  s.ticketStatus === "pending" ||
  (s.ticketsPending ?? 0) > 0;

export function SessionView({
  orgId,
  sessionId,
}: {
  orgId: string;
  sessionId: string;
}) {
  const { org } = useOrg(orgId);
  // While the summary is being written or the ticket is on its way, look again every few seconds, for two minutes
  // at most (a report held by a paused destination stays pending for as long as it is paused).
  const [gaveUp, setGaveUp] = useState(false);
  const session = useApi(Q.session(org.id, sessionId), {
    refetchInterval: (query) =>
      query.state.data && isBusy(query.state.data) && !gaveUp ? 3000 : false,
  });
  const waiting = session.summaryStatus === "pending" && !gaveUp;
  const busy = isBusy(session);
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(() => setGaveUp(true), 120_000);
    return () => clearTimeout(timer);
  }, [busy]);
  const steps = normalizeSteps(session.reproSteps);
  // Replay data comes through this site, which adds the signed-in user's credentials server-side.
  const bff = `/api/bff/orgs/${seg(org.id)}/sessions/${seg(session.id)}`;
  const reporter = session.endUser;
  const params = useSearchParams();
  const startAtMs = parseMoment(params.get("t"));
  const { comments } = useApi(Q.comments(org.id, session.id));
  const Comments = useCommentsTab(org.id, session.id);
  const env = ENV_ROWS.filter(([key]) => session.env?.[key]);

  const time = duration(session.startedAt, session.endedAt);
  const title = titleOf(session);
  const admin = atLeast(org.role, "admin");
  useDocumentTitle(title);

  const ticket = (
    <Section
      title="Ticket"
      action={
        session.status !== "active" && (
          <TicketStatus status={session.ticketStatus} />
        )
      }
    >
      <div className="space-y-3">
        {hasTickets(session) ? (
          <div className="flex flex-wrap gap-x-5 gap-y-1">
            <TicketLinks session={session} variant="inline" />
          </div>
        ) : session.ticketStatus === "failed" ? (
          <p className="text-destructive">
            {session.ticketError || "The ticket could not be created."}
          </p>
        ) : session.ticketStatus === "skipped" ? (
          <p className="text-muted-foreground">
            {session.ticketSkipReason === "empty"
              ? "Nothing was reported (no speech and no page errors, clicks or navigation), so no ticket was made."
              : "No issue tracker is connected to this project."}
          </p>
        ) : (
          <p className="text-muted-foreground">
            {session.status === "active"
              ? "A ticket is drafted when the recording ends."
              : "The ticket is being drafted."}
          </p>
        )}
        {session.ticketStatus === "failed" && admin && (
          <RetryTicket orgId={org.id} sessionId={session.id} />
        )}
        {session.ticketStatus === "skipped" && admin && (
          <div className="flex flex-wrap items-center gap-2">
            <RetryTicket
              orgId={org.id}
              sessionId={session.id}
              label={
                session.ticketSkipReason === "empty"
                  ? "Send anyway"
                  : "Send to connected trackers"
              }
            />
            <LinkButton
              variant="outline"
              href={`/dashboard/${org.id}/projects/${seg(session.projectId)}/integrations`}
            >
              Connect a tracker
            </LinkButton>
          </div>
        )}
        {session.status !== "active" && (
          <Suspense fallback={<ListSkeleton rows={1} />}>
            <SessionDeliveries
              orgId={org.id}
              projectId={session.projectId}
              sessionId={session.id}
              canEdit={admin}
            />
          </Suspense>
        )}
      </div>
    </Section>
  );

  const summary = (
    <>
      <SummaryCard session={session} waiting={waiting} />
      {steps.length > 0 && (
        <section className="space-y-2">
          <h2 className="text-lg font-semibold">Steps to reproduce</h2>
          <ol className="list-decimal space-y-1.5 pl-5">
            {steps.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
        </section>
      )}
    </>
  );

  const details = (
    <>
      {ticket}
      <Section title="Details">
        <dl className="grid gap-4 sm:grid-cols-2">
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
            <span title={session.userAgent}>
              {describeBrowser(session.userAgent)}
            </span>
          </Detail>
          <Detail label="Session ID">
            <span className="flex items-start gap-2">
              <code className="sb-code min-w-0 break-all">{session.id}</code>
              <CopyButton value={session.id} label="Copy session ID" iconOnly />
            </span>
          </Detail>
        </dl>
      </Section>
      {env.length > 0 && (
        <Section title="Environment">
          <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {env.map(([key, label]) => (
              <Detail key={key} label={label}>
                <span className="break-all">{session.env?.[key]}</span>
              </Detail>
            ))}
          </dl>
        </Section>
      )}
      <details className="group rounded-card border border-border bg-card">
        <summary className="cursor-pointer rounded-card px-5 py-4 text-lg font-semibold outline-none focus-visible:ring-2 focus-visible:ring-ring">
          Raw page context and model usage
        </summary>
        <div className="space-y-4 border-t border-border p-5">
          <p className="text-sm text-muted-foreground">
            Stored: {session.mediaChunks} video chunks, {session.replaySegments}{" "}
            replay segments
          </p>
          <pre className="sb-code max-h-96 overflow-auto rounded-md bg-muted p-3">
            {JSON.stringify(session.context, null, 2) ?? "none"}
          </pre>
          <pre className="sb-code max-h-60 overflow-auto rounded-md bg-muted p-3">
            {JSON.stringify(session.usage, null, 2) ?? "none"}
          </pre>
        </div>
      </details>
    </>
  );

  return (
    <>
      <PageHeader
        title={title}
        description={
          session.url ? (
            <span className="break-all">{session.url}</span>
          ) : undefined
        }
      >
        <SessionStatus status={session.status} />
        <CopyButton value={() => window.location.href} label="Copy link" />
        <TicketLinks session={session} variant="header" />
        {admin && <DeleteSession orgId={org.id} sessionId={session.id} />}
      </PageHeader>
      <SessionChips session={session} />
      <Suspense fallback={<div className="h-8" />}>
        <TriageBar orgId={org.id} session={session} />
      </Suspense>
      {session.ticketStatus === "failed" && !session.ticketUrl && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-card border border-destructive/40 bg-lz-red px-4 py-3 text-lz-red-fg"
        >
          <p className="min-w-0 flex-1 font-medium">
            The ticket could not be created:{" "}
            {session.ticketError || "no reason was given."}
          </p>
          {admin && <RetryTicket orgId={org.id} sessionId={session.id} />}
        </div>
      )}

      <SessionPlayback
        key={session.id}
        sessionId={session.id}
        startedAt={session.startedAt}
        eventsUrl={`${bff}/events`}
        mediaUrl={session.mediaChunks > 0 ? `${bff}/media` : null}
        transcript={session.transcript}
        context={session.context}
        summary={summary}
        details={details}
        comments={Comments}
        commentCount={comments.length}
        startAtMs={startAtMs}
      />
    </>
  );
}
