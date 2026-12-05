"use client";

import {
  useEffect,
  useOptimistic,
  useRef,
  useState,
  useTransition,
} from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ExternalLink, X } from "lucide-react";
import { toast } from "sonner";
import { cn } from "@/lib/cn";
import { PrefetchLink } from "@/components/app/prefetch-link";
import { Button } from "@/components/ui/button";
import {
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { FACETS, FACET_LABEL } from "@/lib/insights";
import type { Member, Session, TriagePatch } from "@/lib/platform";
import { changes } from "@/lib/query/changes";
import { usePrefetchHref } from "@/lib/query/hooks";
import {
  RANGES,
  STATUSES,
  forProjects,
  isNarrowed,
  parseFilter,
} from "@/lib/sessions-filter";
import { summarising, titleOf } from "@/lib/session-text";
import {
  PRIORITIES,
  PRIORITY_LABEL,
  TRIAGE_LABEL,
  TRIAGE_STATES,
  stateForKey,
  triageOf,
} from "@/lib/triage";
import { SessionStatusDot, TicketStatus, duration } from "./bits";
import { selectClass } from "./confirm";
import { RelativeTime } from "./relative-time";
import { SeverityLozenge } from "./session-summary";
import { useOneKeys } from "./keys";
import { SaveViewButton } from "./saved-views";
import { SortHead } from "./sort";
import {
  Assignee,
  PRIORITY_OPTIONS,
  PriorityLabel,
  Picker,
  STATE_OPTIONS,
  TriageState,
  assigneeOptions,
  memberName,
  triageDone,
} from "./triage";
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

const TRIAGE = [
  ["", "Any state"],
  ["open", "Open"],
  ...TRIAGE_STATES.map((value) => [value, TRIAGE_LABEL[value]] as const),
] as const;

const PRIORITY = [
  ["", "Any priority"],
  ...PRIORITIES.map((value) => [value, PRIORITY_LABEL[value]] as const),
  ["none", "No priority"],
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
  orgId,
  projects,
  members,
  meId,
  nav: { params, set, clear, pending },
}: {
  orgId: string;
  projects: { id: string; name: string }[];
  members: Member[];
  meId: string;
  nav: ReturnType<typeof useSessionParams>;
}) {
  // Chosen before React attaches, a value would be dropped: the controls wait for it.
  const ready = useHydrated();
  const q = params.get("q");
  const filter = forProjects(
    parseFilter((name) => params.get(name)),
    projects,
  );
  const narrowed = isNarrowed(filter);
  const assignee = params.get("assignee") ?? "";
  const people = [
    ["", "Anyone"],
    ["me", "Me"],
    ["none", "Nobody"],
    ...members
      .filter((m) => m.userId !== meId)
      .map((m) => [m.userId, memberName(m)] as const),
    // A filter on someone who has since left still says who it is about.
    ...(assignee &&
    !["me", "none"].includes(assignee) &&
    !members.some((m) => m.userId === assignee)
      ? [[assignee, "Former member"] as const]
      : []),
  ] as const;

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
        className={`${selectClass} min-w-36 max-w-full max-[25rem]:w-full`}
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
      {select("filter-triage", "Triage", "triage", TRIAGE)}
      {select("filter-assignee", "Assignee", "assignee", people)}
      {select("filter-priority", "Priority", "priority", PRIORITY)}
      {select("filter-status", "Status", "status", STATUS)}
      {select("filter-range", "Created", "range", RANGE)}
      {FACETS.filter((name) => params.get(name)).map((name) => (
        <Button
          key={name}
          variant="outline"
          disabled={!ready}
          onClick={() => set(name, "")}
        >
          <X aria-hidden="true" />
          {FACET_LABEL[name]}: {params.get(name)}
        </Button>
      ))}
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
      {/* A saved view keeps the list's own filters; the environment chips are not among them. */}
      {narrowed && !filter.facets && (
        <SaveViewButton orgId={orgId} filter={filter} />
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
  "min-w-0 truncate font-medium text-foreground hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

const MAX_BULK = 100;
const box =
  "size-4 cursor-pointer rounded-[3px] accent-primary focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";
// Below 1536 px the table keeps what triage needs: the rest stays in the DOM (and is read out) but takes no width.
const WIDE = "max-2xl:hidden";
const WORD = "max-2xl:sr-only";
// Below 1280 px the Report column needs the room more: the reporter is on the session's page, and the status
// dot keeps its word for screen readers and the tooltip.
const NARROW = "max-xl:hidden";

/**
 * The bar that appears once rows are chosen: one triage change for all of them (up to 100, the API's limit).
 */
function BulkBar({
  orgId,
  ids,
  members,
  meId,
  onDone,
}: {
  orgId: string;
  ids: string[];
  members: Member[];
  meId: string;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const tooMany = ids.length > MAX_BULK;

  async function apply(fields: TriagePatch) {
    setBusy(true);
    const result = await changes.bulkUpdateSessions(orgId, ids, fields);
    setBusy(false);
    if (!result.ok) return void toast.error(result.error);
    toast.success(triageDone(fields, members, ids.length));
    onDone();
  }

  const trigger = (
    <Button variant="outline" size="sm" disabled={busy || tooMany} />
  );
  return (
    <section
      aria-label="Bulk triage"
      className="fixed inset-x-4 bottom-4 z-40 mx-auto flex max-w-max flex-wrap items-center gap-2 rounded-card border border-border bg-popover px-3 py-2 text-body shadow-lg"
    >
      <p role="status" className="px-1 font-semibold tabular-nums">
        {ids.length} selected
        {tooMany && (
          <span className="ml-2 font-normal text-destructive">
            Choose up to {MAX_BULK}
          </span>
        )}
      </p>
      <Picker
        label="Set state"
        options={STATE_OPTIONS}
        onPick={(triage) => void apply({ triage })}
        trigger={trigger}
      >
        State
        <ChevronDown aria-hidden="true" />
      </Picker>
      <Picker
        label="Set priority"
        options={PRIORITY_OPTIONS}
        onPick={(priority) => void apply({ priority })}
        trigger={trigger}
      >
        Priority
        <ChevronDown aria-hidden="true" />
      </Picker>
      <Picker
        label="Assign to"
        options={assigneeOptions(members, meId)}
        onPick={(assigneeId) => void apply({ assigneeId })}
        trigger={trigger}
      >
        Assignee
        <ChevronDown aria-hidden="true" />
      </Picker>
      <Button variant="ghost" size="sm" onClick={onDone}>
        <X aria-hidden="true" />
        Clear selection
      </Button>
    </section>
  );
}

/**
 * The rows are in the order the API sent them, which is the only order a list that is read a page at a time can
 * have: Created, newest first or oldest first, is the one column that sorts.
 *
 * A member triages from here: tick rows (or `x` on the row the cursor is on) for the bulk bar; `j` and `k` move the
 * cursor, Enter opens the row, and 1 to 5, `e` (resolve) and `i` (take it) act on the ticked rows, or on the cursor's
 * row when none is ticked. Esc clears the ticks.
 */
export function SessionsTable({
  orgId,
  sessions,
  projectNames,
  members,
  meId,
  canTriage,
  order,
  onOrder,
}: {
  orgId: string;
  sessions: Session[];
  projectNames: Record<string, string>;
  members: Member[];
  meId: string;
  canTriage: boolean;
  order: "asc" | "desc";
  onOrder: (order: "asc" | "desc") => void;
}) {
  const router = useRouter();
  const warm = usePrefetchHref();
  const ready = useHydrated();
  useSummaryPolling(orgId, sessions);
  const base = `/dashboard/${orgId}/sessions`;
  const table = useRef<HTMLTableElement>(null);
  const [cursor, setCursor] = useState(-1);
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set());
  // Rows that left the list (another filter, a refetch) are not acted on.
  const chosen = sessions.filter((s) => ticked.has(s.id)).map((s) => s.id);
  const all = chosen.length > 0 && chosen.length === sessions.length;

  const toggle = (id: string) =>
    setTicked((was) => {
      const next = new Set(was);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const move = (by: number) => {
    const next = Math.min(Math.max(cursor + by, 0), sessions.length - 1);
    setCursor(next);
    table.current
      ?.querySelector<HTMLElement>(`tbody tr:nth-child(${next + 1}) a`)
      ?.focus();
  };
  const targets = () =>
    chosen.length > 0 ? chosen : sessions[cursor] ? [sessions[cursor].id] : [];
  async function act(fields: TriagePatch) {
    const ids = targets();
    if (ids.length === 0) return false;
    const result =
      ids.length === 1
        ? await changes.updateSession(orgId, ids[0]!, fields)
        : await changes.bulkUpdateSessions(orgId, ids, fields);
    if (result.ok)
      toast.success(
        triageDone(fields, members, ids.length > 1 ? ids.length : undefined),
      );
    else toast.error(result.error);
  }

  useOneKeys(
    {
      j: () => move(1),
      k: () => move(-1),
      x: () =>
        sessions[cursor] ? toggle(sessions[cursor].id) : (false as const),
      Escape: () => (chosen.length ? setTicked(new Set()) : false),
      ...(canTriage && {
        ...Object.fromEntries(
          ["1", "2", "3", "4", "5"].map((key) => [
            key,
            () =>
              targets().length > 0 && void act({ triage: stateForKey(key)! }),
          ]),
        ),
        e: () => targets().length > 0 && void act({ triage: "resolved" }),
        i: () => targets().length > 0 && void act({ assigneeId: meId }),
      }),
    },
    ready && sessions.length > 0,
  );

  return (
    <>
      {/* Wide screens: a dense table. Its own box, not a scroll container, so the header can stick. */}
      <div className="hidden overflow-clip rounded-card border border-border bg-card sm:block">
        <table ref={table} data-slot="table" className="w-full text-sm">
          <TableHeader className="[&_th]:sticky [&_th]:top-14 [&_th]:z-10 [&_th]:bg-muted">
            <TableRow>
              {canTriage && (
                <TableHead className="w-10">
                  <label className="grid size-6 place-items-center">
                    <input
                      type="checkbox"
                      className={box}
                      aria-label="Select every session shown"
                      disabled={!ready}
                      checked={all}
                      ref={(el) => {
                        if (el) el.indeterminate = chosen.length > 0 && !all;
                      }}
                      onChange={() =>
                        setTicked(
                          all
                            ? new Set()
                            : new Set(
                                sessions.slice(0, MAX_BULK).map((s) => s.id),
                              ),
                        )
                      }
                    />
                  </label>
                </TableHead>
              )}
              <TableHead>
                <span className="max-xl:sr-only">Status</span>
              </TableHead>
              <TableHead className="w-full">Report</TableHead>
              {/* Fixed widths: a triage change never moves the columns, and nothing in them wraps. */}
              <TableHead className="w-32">State</TableHead>
              <TableHead className="w-12 2xl:w-32">Priority</TableHead>
              <TableHead className="w-12 2xl:w-40">Assignee</TableHead>
              <TableHead className={WIDE}>Severity</TableHead>
              <TableHead className={WIDE}>Project</TableHead>
              <TableHead className={NARROW}>Reporter</TableHead>
              <TableHead className={WIDE}>Duration</TableHead>
              <SortHead
                label="Created"
                direction={order === "asc" ? "ascending" : "descending"}
                onSort={() => onOrder(order === "asc" ? "desc" : "asc")}
                disabled={!ready}
              />
              <TableHead className={WIDE}>Ticket</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {sessions.map((s, index) => {
              const href = `${base}/${s.id}`;
              const title = summarising(s) ? "Summarising…" : titleOf(s);
              return (
                <TableRow
                  key={s.id}
                  data-state={ticked.has(s.id) ? "selected" : undefined}
                  // 43 + the 1 px row border: one row is 44 px.
                  className={cn(
                    "h-[43px] cursor-pointer",
                    index === cursor &&
                      "shadow-[inset_3px_0_0_var(--color-primary)]",
                  )}
                  onMouseEnter={() => warm(href)}
                  onFocus={() => setCursor(index)}
                  onClick={(event) => {
                    // The link inside is the real control; the rest of the row is a bigger target for it.
                    if (
                      !(event.target as HTMLElement).closest(
                        "a,button,input,label",
                      )
                    )
                      router.push(href);
                  }}
                >
                  {canTriage && (
                    <TableCell>
                      <label className="grid size-6 place-items-center">
                        <input
                          type="checkbox"
                          className={box}
                          aria-label={`Select ${title}`}
                          disabled={!ready}
                          checked={ticked.has(s.id)}
                          onChange={() => toggle(s.id)}
                        />
                      </label>
                    </TableCell>
                  )}
                  <TableCell>
                    <SessionStatusDot status={s.status} compact={WORD} />
                  </TableCell>
                  {/* max-w-0 with w-full: this column takes what the others leave, and clips inside it. The title
                      shrinks last: the path only gets what the title leaves, and is dropped when the column is narrow. */}
                  <TableCell className="w-full max-w-0 overflow-hidden">
                    <div className="@container flex min-w-0 items-baseline gap-2">
                      <PrefetchLink href={href} className={link} title={title}>
                        <ReportTitle session={s} />
                      </PrefetchLink>
                      <span
                        className="hidden min-w-16 flex-1 basis-0 truncate text-muted-foreground @xs:block"
                        title={s.url}
                      >
                        {s.url ? path(s.url) : "Unknown page"}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell>
                    <TriageState state={triageOf(s)} />
                  </TableCell>
                  <TableCell>
                    <PriorityLabel
                      priority={s.priority ?? null}
                      compact={WORD}
                    />
                  </TableCell>
                  <TableCell className="max-w-40">
                    <Assignee
                      members={members}
                      id={s.assigneeId}
                      compact={WORD}
                    />
                  </TableCell>
                  <TableCell className={WIDE}>
                    <SeverityLozenge severity={s.severity} />
                  </TableCell>
                  <TableCell
                    className={cn("max-w-44 truncate", WIDE)}
                    title={projectNames[s.projectId] ?? s.projectId}
                  >
                    {projectNames[s.projectId] ?? s.projectId}
                  </TableCell>
                  <TableCell
                    className={cn("max-w-36 truncate", NARROW)}
                    title={s.endUser?.userId}
                  >
                    {s.endUser?.userId ?? (
                      <span className="text-muted-foreground">Anonymous</span>
                    )}
                  </TableCell>
                  <TableCell className={cn("tabular-nums", WIDE)}>
                    {duration(s.startedAt, s.endedAt) ?? "—"}
                  </TableCell>
                  <TableCell className="tabular-nums">
                    <RelativeTime iso={s.startedAt} />
                  </TableCell>
                  <TableCell className={WIDE}>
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
              <TriageState state={triageOf(s)} />
              {s.priority && <PriorityLabel priority={s.priority} />}
              {s.assigneeId && <Assignee members={members} id={s.assigneeId} />}
              <span className="[overflow-wrap:anywhere]">
                {projectNames[s.projectId] ?? s.projectId}
              </span>
              <RelativeTime iso={s.startedAt} />
            </p>
          </li>
        ))}
      </ul>

      {canTriage && chosen.length > 0 && (
        <BulkBar
          orgId={orgId}
          ids={chosen}
          members={members}
          meId={meId}
          onDone={() => setTicked(new Set())}
        />
      )}
    </>
  );
}
