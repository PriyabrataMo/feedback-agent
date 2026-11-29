"use client";

import { useEffect, useOptimistic, useTransition } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { ExternalLink, X } from "lucide-react";
import { PrefetchLink } from "@/components/app/prefetch-link";
import { Button } from "@/components/ui/button";
import {
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Session } from "@/lib/platform";
import { usePrefetchHref } from "@/lib/query/hooks";
import {
  RANGES,
  STATUSES,
  forProjects,
  isNarrowed,
  parseFilter,
} from "@/lib/sessions-filter";
import { summarising, titleOf } from "@/lib/session-text";
import { SessionStatusDot, TicketStatus, duration } from "./bits";
import { selectClass } from "./confirm";
import { RelativeTime } from "./relative-time";
import { SeverityLozenge } from "./session-summary";
import { SortHead } from "./sort";
import { useHydrated } from "./until-hydrated";

const STATUS_LABEL = {
  active: "Recording",
  ended: "Ended",
  abandoned: "Abandoned",
} as const;
const STATUS = [
  ["", "Any status"],
  ...STATUSES.map((value) => [value, STATUS_LABEL[value]] as const),
] as const;

const RANGE_LABEL = {
  "1": "Last 24 hours",
  "7": "Last 7 days",
  "30": "Last 30 days",
} as const;
const RANGE = [
  ["", "Any time"],
  ...RANGES.map((value) => [value, RANGE_LABEL[value]] as const),
] as const;

/**
 * The list's filters and order are the URL. Every list change needs the API, so for a moment `useSearchParams`
 * still holds the old ones: `params` is what the controls show (the choice at once, then the router's value once
 * it has caught up), and `pending` says a change is on its way.
 */
export function useSessionParams() {
  const pathname = usePathname();
  const [pending, start] = useTransition();
  const [shown, show] = useOptimistic(useSearchParams().toString());

  // The next URL starts from the address bar, not from `params`: a change still loading is already in it,
  // and starting from the router's older value would undo it.
  function set(key: string, value: string) {
    const next = new URLSearchParams(window.location.search);
    if (value) next.set(key, value);
    else next.delete(key);
    const qs = next.toString();
    start(() => {
      show(qs);
      window.history.pushState(null, "", qs ? `${pathname}?${qs}` : pathname);
    });
  }
  /** Every filter, the search and the order back to their defaults. */
  function clear() {
    start(() => {
      show("");
      window.history.pushState(null, "", pathname);
    });
  }
  return { params: new URLSearchParams(shown), set, clear, pending };
}

/** Project, status and date filters. Each change rewrites the query string. */
export function SessionFilters({
  projects,
  nav: { params, set, clear, pending },
}: {
  projects: { id: string; name: string }[];
  nav: ReturnType<typeof useSessionParams>;
}) {
  // Chosen before React attaches, a value would be dropped: the controls wait for it.
  const ready = useHydrated();
  const q = params.get("q");
  const narrowed = isNarrowed(
    forProjects(
      parseFilter((name) => params.get(name)),
      projects,
    ),
  );

  const select = (
    id: string,
    label: string,
    key: string,
    options: readonly (readonly [string, string])[],
  ) => (
    // One under another on the narrowest screens, each the full width.
    <div className="flex max-w-full min-w-0 flex-col gap-1 max-[25rem]:w-full">
      <label htmlFor={id} className="text-sm font-semibold">
        {label}
      </label>
      <select
        id={id}
        className={`${selectClass} min-w-44 max-w-full max-[25rem]:w-full`}
        value={params.get(key) ?? ""}
        disabled={!ready}
        onChange={(event) => set(key, event.target.value)}
      >
        {options.map(([value, text]) => (
          <option key={value} value={value}>
            {text}
          </option>
        ))}
      </select>
    </div>
  );

  return (
    <div className="flex flex-wrap items-end gap-3">
      {projects.length > 1 &&
        select("filter-project", "Project", "project", [
          ["", "All projects"],
          ...projects.map((p) => [p.id, p.name] as const),
        ])}
      {select("filter-status", "Status", "status", STATUS)}
      {select("filter-range", "Created", "range", RANGE)}
      {q && (
        <Button
          variant="outline"
          disabled={!ready}
          onClick={() => set("q", "")}
        >
          <X aria-hidden="true" />
          Clear “{q}”
        </Button>
      )}
      {narrowed && (
        <Button variant="outline" disabled={!ready} onClick={clear}>
          Clear filters
        </Button>
      )}
      {pending && (
        <p className="pb-2 text-sm text-muted-foreground">Updating…</p>
      )}
    </div>
  );
}

const path = (url: string) => {
  try {
    const u = new URL(url);
    return `${u.host}${u.pathname}`;
  } catch {
    return url;
  }
};

/** While a report is still being summarised, look again every few seconds (for two minutes at most). */
function useSummaryPolling(orgId: string, sessions: Session[]) {
  const client = useQueryClient();
  const waiting = sessions.some((s) => summarising(s));
  useEffect(() => {
    if (!waiting) return;
    const stop = Date.now() + 120_000;
    const timer = setInterval(() => {
      if (Date.now() > stop) clearInterval(timer);
      else
        void client.invalidateQueries({ queryKey: ["org", orgId, "sessions"] });
    }, 4000);
    return () => clearInterval(timer);
  }, [waiting, client, orgId]);
}

/** The name of a report: its title, or "Summarising…" while that is being written. */
function ReportTitle({ session }: { session: Session }) {
  return summarising(session) ? (
    <span className="text-muted-foreground italic" role="status">
      Summarising…
    </span>
  ) : (
    titleOf(session)
  );
}

const link =
  "min-w-0 shrink-[0.2] truncate font-medium text-foreground hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

/**
 * The rows are in the order the API sent them, which is the only order a list that is read a page at a time can
 * have: Created, newest first or oldest first, is the one column that sorts.
 */
export function SessionsTable({
  orgId,
  sessions,
  projectNames,
  order,
  onOrder,
}: {
  orgId: string;
  sessions: Session[];
  projectNames: Record<string, string>;
  order: "asc" | "desc";
  onOrder: (order: "asc" | "desc") => void;
}) {
  const router = useRouter();
  const warm = usePrefetchHref();
  const ready = useHydrated();
  useSummaryPolling(orgId, sessions);
  const base = `/dashboard/${orgId}/sessions`;

  return (
    <>
      {/* Wide screens: a dense table. Its own box, not a scroll container, so the header can stick. */}
      <div className="hidden overflow-clip rounded-card border border-border bg-card sm:block">
        <table data-slot="table" className="w-full text-sm">
          <TableHeader className="[&_th]:sticky [&_th]:top-14 [&_th]:z-10 [&_th]:bg-muted">
            <TableRow>
              <TableHead>Status</TableHead>
              <TableHead className="w-full">Report</TableHead>
              <TableHead>Severity</TableHead>
              <TableHead>Project</TableHead>
              <TableHead>Reporter</TableHead>
              <TableHead>Duration</TableHead>
              <SortHead
                label="Created"
                direction={order === "asc" ? "ascending" : "descending"}
                onSort={() => onOrder(order === "asc" ? "desc" : "asc")}
                disabled={!ready}
              />
              <TableHead>Ticket</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sessions.map((s) => {
              const href = `${base}/${s.id}`;
              return (
                <TableRow
                  key={s.id}
                  // 43 + the 1 px row border: one row is 44 px.
                  className="h-[43px] cursor-pointer"
                  onMouseEnter={() => warm(href)}
                  onClick={(event) => {
                    // The link inside is the real control; the rest of the row is a bigger target for it.
                    if (!(event.target as HTMLElement).closest("a,button"))
                      router.push(href);
                  }}
                >
                  <TableCell>
                    <SessionStatusDot status={s.status} />
                  </TableCell>
                  {/* max-w-0 with w-full: this column takes what the others leave, and truncates inside it. */}
                  <TableCell className="w-full max-w-0">
                    <div className="flex min-w-0 items-baseline gap-2">
                      <PrefetchLink href={href} className={link}>
                        <ReportTitle session={s} />
                      </PrefetchLink>
                      <span
                        className="max-w-[30%] min-w-0 truncate text-muted-foreground"
                        title={s.url}
                      >
                        {s.url ? path(s.url) : "Unknown page"}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell>
                    <SeverityLozenge severity={s.severity} />
                  </TableCell>
                  <TableCell
                    className="max-w-44 truncate"
                    title={projectNames[s.projectId] ?? s.projectId}
                  >
                    {projectNames[s.projectId] ?? s.projectId}
                  </TableCell>
                  <TableCell
                    className="max-w-36 truncate"
                    title={s.endUser?.userId}
                  >
                    {s.endUser?.userId ?? (
                      <span className="text-muted-foreground">Anonymous</span>
                    )}
                  </TableCell>
                  <TableCell className="tabular-nums">
                    {duration(s.startedAt, s.endedAt) ?? "—"}
                  </TableCell>
                  <TableCell className="tabular-nums">
                    <RelativeTime iso={s.startedAt} />
                  </TableCell>
                  <TableCell>
                    {s.ticketUrl ? (
                      <a
                        href={s.ticketUrl}
                        target="_blank"
                        rel="noreferrer noopener"
                        className="inline-flex items-center gap-1 font-medium text-foreground hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                      >
                        Open ticket
                        <ExternalLink aria-hidden="true" className="size-3.5" />
                        <span className="sr-only">(opens in a new tab)</span>
                      </a>
                    ) : s.status === "active" ||
                      s.ticketStatus === "skipped" ? (
                      // Nothing to show: still recording, or the project has no tracker to send to.
                      <span className="text-muted-foreground">—</span>
                    ) : (
                      <TicketStatus status={s.ticketStatus} />
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </table>
      </div>

      {/* Phones: a card per report, the whole card a link. */}
      <ul className="space-y-2 sm:hidden">
        {sessions.map((s) => (
          <li
            key={s.id}
            className="relative rounded-card border border-border bg-card p-3 focus-within:ring-2 focus-within:ring-ring"
          >
            <div className="flex items-start justify-between gap-3">
              <PrefetchLink
                href={`${base}/${s.id}`}
                className="min-w-0 font-medium [overflow-wrap:anywhere] outline-none after:absolute after:inset-0"
              >
                <ReportTitle session={s} />
              </PrefetchLink>
              <SeverityLozenge severity={s.severity} />
            </div>
            <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
              <SessionStatusDot status={s.status} />
              <span className="[overflow-wrap:anywhere]">
                {projectNames[s.projectId] ?? s.projectId}
              </span>
              <RelativeTime iso={s.startedAt} />
            </p>
          </li>
        ))}
      </ul>
    </>
  );
}
