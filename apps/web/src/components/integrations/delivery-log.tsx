"use client";

import Link from "next/link";
import { Fragment, useState, useTransition } from "react";
import { ChevronRight } from "lucide-react";
import { toast } from "sonner";
import { EmptyState, Lozenge } from "@/components/app/bits";
import { selectClass } from "@/components/app/confirm";
import { LocalTime } from "@/components/app/local-time";
import { Button } from "@/components/ui/button";
import { friendlyError } from "@/lib/delivery-text";
import { changes } from "@/lib/query/changes";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { KIND_LABEL, type Delivery } from "./types";

type Ids = { orgId: string; projectId: string };

export const DELIVERY_STATUS: Record<
  Delivery["status"],
  ["green" | "yellow" | "red" | "neutral" | "blue", string]
> = {
  pending: ["yellow", "Pending"],
  running: ["blue", "Sending"],
  succeeded: ["green", "Delivered"],
  dead: ["red", "Failed"],
  cancelled: ["neutral", "Cancelled"],
};

const FILTERS = [
  ["all", "All"],
  ["succeeded", "Delivered"],
  ["dead", "Failed"],
  ["pending", "Pending"],
] as const;
type Filter = (typeof FILTERS)[number][0];

const matches = (d: Delivery, filter: Filter) =>
  filter === "all" ||
  (filter === "pending"
    ? d.status === "pending" || d.status === "running"
    : d.status === filter);

/** "1 of 12 tries": how many times it has been sent and how many it gets before it is given up. */
export const tries = (d: Pick<Delivery, "attempts" | "maxAttempts">) =>
  `${d.attempts} of ${d.maxAttempts} ${d.maxAttempts === 1 ? "try" : "tries"}`;

/** A failed delivery gets its tries again; a waiting one is sent now instead of at its next try. */
export function Retry({ ids, delivery }: { ids: Ids; delivery: Delivery }) {
  const [pending, start] = useTransition();
  const waiting = delivery.status === "pending";
  return (
    <Button
      size="sm"
      variant="outline"
      disabled={pending}
      onClick={() =>
        start(async () => {
          const result = await changes.retryDelivery(
            ids.orgId,
            ids.projectId,
            delivery.id,
          );
          if (result.ok)
            toast.success(waiting ? "Sending now" : "Queued again");
          else toast.error(result.error);
        })
      }
    >
      {pending ? "Queuing…" : waiting ? "Retry now" : "Retry"}
    </Button>
  );
}

/** What came of a delivery: the item it made, or what went wrong in words (the raw text in the tooltip). */
export function Outcome({ d }: { d: Delivery }) {
  if (d.externalUrl)
    return (
      <a
        href={d.externalUrl}
        target="_blank"
        rel="noreferrer"
        className="text-primary underline-offset-2 hover:underline"
      >
        {d.externalId ?? "Open"}
      </a>
    );
  if (d.lastError)
    return (
      <span className="text-destructive" title={d.lastError}>
        {friendlyError(d.lastError)}
      </span>
    );
  return d.lastCode ? <>HTTP {d.lastCode}</> : null;
}

// Below 1280 px the log keeps what says whether a report landed; these stay in each row's details.
const NARROW = "max-xl:hidden";

function Details({ d }: { d: Delivery }) {
  const rows: [string, React.ReactNode][] = [
    [
      "Delivery",
      <code key="i" className="sb-code">
        {d.id}
      </code>,
    ],
    [
      "Event",
      <code key="e" className="sb-code">
        {d.event}
      </code>,
    ],
    [
      "Event ID",
      <code key="v" className="sb-code">
        {d.eventId}
      </code>,
    ],
    ["Destination", KIND_LABEL[d.kind]],
    ["Tries", tries(d)],
    ["HTTP status", d.lastCode ?? "—"],
    ["Took", d.lastLatencyMs == null ? "—" : `${d.lastLatencyMs} ms`],
    [
      "Raw error",
      d.lastError ? (
        <code key="r" className="sb-code">
          {d.lastError}
        </code>
      ) : (
        "—"
      ),
    ],
    ["Created", <LocalTime key="c" iso={d.createdAt} />],
    ...(d.status === "pending" && d.nextAttemptAt
      ? [
          ["Next try", <LocalTime key="n" iso={d.nextAttemptAt} />] as [
            string,
            React.ReactNode,
          ],
        ]
      : []),
  ];
  return (
    <div className="space-y-2 px-5 py-3">
      <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-sm font-semibold text-muted-foreground">
              {label}
            </dt>
            <dd className="[overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="text-sm text-muted-foreground">
        Showbug keeps the status, timing and error of each delivery, not the
        request or response bodies.
      </p>
    </div>
  );
}

export function DeliveryLog({
  ids,
  deliveries,
  canEdit,
  held = [],
}: {
  ids: Ids;
  deliveries: Delivery[];
  canEdit: boolean;
  /** Destinations that are paused: what is pending for them is waiting for a resume, not for a retry. */
  held?: string[];
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const [open, setOpen] = useState<string | null>(null);
  if (deliveries.length === 0) {
    return (
      <div className="p-5">
        <EmptyState
          title="No deliveries yet"
          body="When a report finishes, each connected integration gets a delivery here. A test event shows up here too."
        />
      </div>
    );
  }
  const shown = deliveries.filter((d) => matches(d, filter));
  return (
    <>
      <div className="flex flex-wrap items-center gap-3 border-b border-border px-5 py-3">
        <label htmlFor="delivery-status" className="text-sm font-semibold">
          Status
        </label>
        <select
          id="delivery-status"
          className={selectClass}
          value={filter}
          onChange={(event) => setFilter(event.target.value as Filter)}
        >
          {FILTERS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <p className="text-sm text-muted-foreground" aria-live="polite">
          {shown.length} of {deliveries.length}
        </p>
      </div>
      {shown.length === 0 ? (
        <p className="p-5 text-muted-foreground">
          No deliveries with that status.
        </p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-10 pl-5">
                <span className="sr-only">Details</span>
              </TableHead>
              <TableHead>When</TableHead>
              <TableHead className={NARROW}>Destination</TableHead>
              <TableHead>Report</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className={NARROW}>Tries</TableHead>
              <TableHead>Result</TableHead>
              <TableHead className="pr-5" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {shown.map((d) => {
              const [tone, label] = DELIVERY_STATUS[d.status];
              const expanded = open === d.id;
              return (
                <Fragment key={d.id}>
                  <TableRow>
                    <TableCell className="pl-5">
                      <button
                        type="button"
                        aria-expanded={expanded}
                        aria-label={`${expanded ? "Hide" : "Show"} details of this delivery`}
                        onClick={() => setOpen(expanded ? null : d.id)}
                        className="grid size-6 place-items-center rounded-sm text-muted-foreground outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <ChevronRight
                          aria-hidden="true"
                          className={`size-4 transition-transform ${expanded ? "rotate-90" : ""}`}
                        />
                      </button>
                    </TableCell>
                    <TableCell className="whitespace-nowrap">
                      <LocalTime iso={d.createdAt} />
                    </TableCell>
                    <TableCell className={NARROW}>
                      {KIND_LABEL[d.kind]}
                    </TableCell>
                    <TableCell className="w-full max-w-0 truncate">
                      {d.test ? (
                        <span className="inline-flex items-center gap-2">
                          <Lozenge>Test</Lozenge>
                          <span className="text-muted-foreground">
                            {d.testIssue ? "Test issue" : "Test event"}
                          </span>
                        </span>
                      ) : (
                        <Link
                          className="font-medium text-foreground underline-offset-2 hover:underline"
                          href={`/dashboard/${ids.orgId}/sessions/${d.sessionId}`}
                          title={d.event}
                        >
                          {d.sessionTitle ?? "Recorded session"}
                        </Link>
                      )}
                    </TableCell>
                    <TableCell>
                      <Lozenge tone={tone}>{label}</Lozenge>
                    </TableCell>
                    <TableCell
                      className={`whitespace-nowrap tabular-nums ${NARROW}`}
                    >
                      {tries(d)}
                    </TableCell>
                    <TableCell className="max-w-64 min-w-40 text-sm whitespace-normal [overflow-wrap:anywhere]">
                      <Outcome d={d} />
                      {d.status === "pending" &&
                      held.includes(d.destinationId) ? (
                        <span className="block text-muted-foreground">
                          Held while the destination is paused
                        </span>
                      ) : (
                        d.status === "pending" &&
                        d.nextAttemptAt && (
                          <span className="block text-muted-foreground">
                            Next try <LocalTime iso={d.nextAttemptAt} />
                          </span>
                        )
                      )}
                    </TableCell>
                    <TableCell className="pr-5 text-right">
                      {canEdit &&
                        !d.test &&
                        (d.status === "dead" ||
                          (d.status === "pending" &&
                            !held.includes(d.destinationId))) && (
                          <Retry ids={ids} delivery={d} />
                        )}
                    </TableCell>
                  </TableRow>
                  {expanded && (
                    <TableRow className="bg-muted/30 hover:bg-muted/30">
                      <TableCell colSpan={8} className="p-0 whitespace-normal">
                        <Details d={d} />
                      </TableCell>
                    </TableRow>
                  )}
                </Fragment>
              );
            })}
          </TableBody>
        </Table>
      )}
    </>
  );
}
