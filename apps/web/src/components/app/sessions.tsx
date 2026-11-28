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
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { Session } from "@/lib/platform";
import { SessionStatus, TicketStatus, duration } from "./bits";
import { selectClass } from "./confirm";
import { LocalTime } from "./local-time";
import { time, useSort } from "./sort";

const STATUS = [
  ["", "Any status"],
  ["active", "Recording"],
  ["ended", "Ended"],
  ["abandoned", "Abandoned"],
] as const;

const RANGE = [
  ["", "Any time"],
  ["1", "Last 24 hours"],
  ["7", "Last 7 days"],
  ["30", "Last 30 days"],
] as const;

/** Project, status and date filters. Each change rewrites the query string. */
export function SessionFilters({
  projects,
}: {
  projects: { id: string; name: string }[];
}) {
  const pathname = usePathname();
  const [pending, start] = useTransition();
  // A project's sessions come from the server, so for a moment `useSearchParams` still holds the old
  // filters. The controls show the choice at once, and drop back to the router's value once it has caught up.
  const [shown, show] = useOptimistic(useSearchParams().toString());
  const params = new URLSearchParams(shown);
  const q = params.get("q");

  // The filters are the URL, and the page reads it from here: changing it needs no trip to the server.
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
        <Button variant="outline" onClick={() => set("q", "")}>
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

export function SessionsTable({
  orgId,
  sessions,
  projectNames,
}: {
  orgId: string;
  sessions: Session[];
  projectNames: Record<string, string>;
}) {
  const span = (s: Session) =>
    s.endedAt ? time(s.endedAt) - time(s.startedAt) : -1;
  const { sorted, head } = useSort(
    sessions,
    {
      status: (s) => s.status,
      summary: (s) => s.summary || s.url,
      project: (s) => projectNames[s.projectId] ?? s.projectId,
      reporter: (s) => s.endUser?.userId ?? "",
      duration: span,
      created: (s) => time(s.startedAt),
      ticket: (s) => s.ticketStatus ?? "",
    },
    { key: "created", desc: true },
  );
  const base = `/dashboard/${orgId}/sessions`;

  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            {head("status", "Status", "w-32")}
            {head("summary", "Report")}
            {head("project", "Project")}
            {head("reporter", "Reporter")}
            {head("duration", "Duration")}
            {head("created", "Created")}
            {head("ticket", "Ticket")}
          </TableRow>
        </TableHeader>
        <TableBody>
          {sorted.map((s) => (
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
                ) : s.status === "active" || s.ticketStatus === "skipped" ? (
                  // Nothing to show: still recording, or the project has no tracker to send to.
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
