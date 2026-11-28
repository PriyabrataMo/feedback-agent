import type { Session } from "@/lib/platform";
import { PRIORITIES, TRIAGE_STATES, type Priority, type Triage } from "@/lib/triage";

/**
 * What narrows the sessions list. Every part lives in the address (`?status=ended&q=cart`), so a link, Back and
 * a reload all mean the same thing, and the server and the browser read it with the same function: the page the
 * server prefetches is the page the browser asks for.
 */
export const STATUSES = ["active", "ended", "abandoned"] as const;
export type Status = (typeof STATUSES)[number];

/** The "Created" choices, in days back. */
export const RANGES = ["1", "7", "30"] as const;
export type Range = (typeof RANGES)[number];

export type SessionFilter = {
  project?: string;
  status?: Status;
  /** Where the report stands in the team's workflow. Missing means every state. */
  triage?: Triage;
  /** `me`, `none` (nobody has it) or a member's user id. */
  assignee?: string;
  /** A priority, or `none` for reports without one. */
  priority?: Priority | "none";
  range?: Range;
  q?: string;
  /** Newest first is the default and is not written down. */
  order?: "asc";
};

/** One page of the list, as the API answers it. `total` is on the first page only. */
export type SessionPage = {
  sessions: Session[];
  nextCursor: string | null;
  total: number | null;
  totalCapped: boolean | null;
};

export const PAGE_SIZE = 50;
export const MAX_SEARCH = 100;
const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

type Read = (name: string) => string | string[] | null | undefined;

/** The filter an address means. Anything unknown or malformed is left out, so a hand-edited link is only ignored. */
export function parseFilter(read: Read): SessionFilter {
  const get = (name: string) => {
    const value = read(name);
    return (Array.isArray(value) ? value[0] : value) ?? "";
  };
  const project = get("project");
  const status = STATUSES.find((s) => s === get("status"));
  const triage = TRIAGE_STATES.find((s) => s === get("triage"));
  const assignee = get("assignee");
  const priority = [...PRIORITIES, "none" as const].find(
    (p) => p === get("priority"),
  );
  const range = RANGES.find((r) => r === get("range"));
  const q = get("q")
    .replace(/\p{Cc}/gu, "")
    .trim()
    .slice(0, MAX_SEARCH);
  return {
    ...(ID.test(project) && { project }),
    ...(status && { status }),
    ...(triage && { triage }),
    ...(["me", "none"].includes(assignee) || ID.test(assignee)
      ? { assignee }
      : {}),
    ...(priority && { priority }),
    ...(range && { range }),
    ...(q && { q }),
    ...(get("order") === "asc" && { order: "asc" as const }),
  };
}

/** Whether anything but the order narrows the list: "No sessions yet" and "None match" are different answers. */
export const isNarrowed = (f: SessionFilter) =>
  Boolean(
    f.project ||
      f.status ||
      f.triage ||
      f.assignee ||
      f.priority ||
      f.range ||
      f.q,
  );

/**
 * The API's query string for the first page of a filter. "Last 7 days" is a moving window, so it is turned
 * into a start time here, at the minute, when the request is made: the cache key keeps "7", not the time.
 */
export function sessionsQuery(filter: SessionFilter, now = Date.now()): string {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
  if (filter.project) params.set("project", filter.project);
  if (filter.status) params.set("status", filter.status);
  if (filter.triage) params.set("triage", filter.triage);
  if (filter.assignee) params.set("assignee", filter.assignee);
  if (filter.priority) params.set("priority", filter.priority);
  if (filter.q) params.set("q", filter.q);
  if (filter.order) params.set("order", filter.order);
  if (filter.range) {
    const since = now - Number(filter.range) * 86_400_000;
    params.set("from", new Date(since - (since % 60_000)).toISOString());
  }
  return params.toString();
}
