"use client";

import { useOptimistic, useTransition } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { ExternalLink, X } from "lucide-react";
import { PrefetchLink } from "@/components/app/prefetch-link";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Session } from "@/lib/platform";
import { RANGES, STATUSES } from "@/lib/sessions-filter";
import { SessionStatus, TicketStatus, duration } from "./bits";
import { selectClass } from "./confirm";
import { LocalTime } from "./local-time";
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
  return { params: new URLSearchParams(shown), set, pending };
}

/** Project, status and date filters. Each change rewrites the query string. */
export function SessionFilters({
  projects,
  nav: { params, set, pending },
}: {
  projects: { id: string; name: string }[];
  nav: ReturnType<typeof useSessionParams>;
}) {
  // Chosen before React attaches, a value would be dropped: the controls wait for it.
  const ready = useHydrated();
  const q = params.get("q");

  const select = (
    id: string,
    label: string,
    key: string,
    options: readonly (readonly [string, string])[],
  ) => (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-semibold">
        {label}
      </label>
      <select
        id={id}
        className={`${selectClass} min-w-44`}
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
  const ready = useHydrated();
  const base = `/dashboard/${orgId}/sessions`;

  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-32">Status</TableHead>
            <TableHead>Report</TableHead>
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
          {sessions.map((s) => (
            <TableRow key={s.id}>
              <TableCell>
                <SessionStatus status={s.status} />
              </TableCell>
              <TableCell className="max-w-md">
                <PrefetchLink
                  href={`${base}/${s.id}`}
                  className="block truncate font-semibold text-primary hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                >
                  {s.summary || "Recorded session"}
                </PrefetchLink>
                <span
                  className="block truncate text-sm text-muted-foreground"
                  title={s.url}
                >
                  {s.url ? path(s.url) : "Unknown page"}
                </span>
              </TableCell>
              <TableCell>{projectNames[s.projectId] ?? s.projectId}</TableCell>
              <TableCell>
                {s.endUser?.userId ?? (
                  <span className="text-muted-foreground">Anonymous</span>
                )}
              </TableCell>
              <TableCell className="tabular-nums">
                {duration(s.startedAt, s.endedAt) ?? "—"}
              </TableCell>
              <TableCell>
                <LocalTime iso={s.startedAt} />
              </TableCell>
              <TableCell>
                {s.ticketUrl ? (
                  <a
                    href={s.ticketUrl}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="inline-flex items-center gap-1 font-medium text-primary hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                  >
                    Open ticket
                    <ExternalLink aria-hidden="true" className="size-3.5" />
                    <span className="sr-only">(opens in a new tab)</span>
                  </a>
                ) : s.status === "active" ? (
                  <span className="text-muted-foreground">—</span>
                ) : (
                  <TicketStatus status={s.ticketStatus} />
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
