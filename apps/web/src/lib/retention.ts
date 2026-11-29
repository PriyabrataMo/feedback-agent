/**
 * An organisation's data lifecycle as the settings page shows it: how long its sessions are kept, and what
 * deleting the organisation does (apps/api, `GET /api/v1/orgs/{org}/retention`).
 */
export type Retention = {
  /** Days a session is kept: the organisation's own setting, 90 until its owner picks another. */
  retentionDays: number;
  /** What an owner may pick: 10, 15, 30, 45, 60 and 90 days. The API refuses anything else. */
  choices: number[];
  /** A longer retention an operator set on request (outside `choices`). The owner can only go back to a choice. */
  custom: boolean;
  default: number;
  /** Days between a deletion being asked for and the data being erased. The API decides it, so no screen says its own. */
  deletionGraceDays: number;
};

export const SUPPORT_EMAIL = "support@showbugai.com";

export const plural = (count: number, word: string) =>
  `${count} ${word}${count === 1 ? "" : "s"}`;

/** How the settings page states the retention: a longer one an operator set says so. */
export function describeRetention({
  retentionDays,
  custom,
}: Pick<Retention, "retentionDays" | "custom">): string {
  const days = plural(retentionDays, "day");
  return custom ? `Custom: ${days}, set by Showbug` : days;
}

/** What the owner is asked before a shorter retention: it deletes reports, and that cannot be taken back. */
export const loweringWarning = (days: number) =>
  `Reports older than ${plural(days, "day")} will be deleted within a day. This can't be undone.`;

/** Whether picking `next` deletes anything sooner, so the change has to be confirmed first. */
export const lowers = (current: number, next: number) => next < current;

const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const WHEN = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$/;

/**
 * Where a deletion lands: a page of its own, because the organisation is hidden the moment it is deleted and
 * nothing under it can be shown. It carries the organisation's id (for support) and the day it is erased.
 */
export function deletedPath(orgId: string, purgeAfter: string): string {
  return `/dashboard/deleted?${new URLSearchParams({ org: orgId, until: purgeAfter })}`;
}

type Param = string | string[] | undefined;

/**
 * Reads that page's address. Anyone can send a link to it, so it takes only what has the shape of an id and of a
 * date and shows nothing else: a crafted link cannot put a sentence of its own on the page.
 */
export function readDeleted(params: { org?: Param; until?: Param }): {
  org: string | null;
  until: string | null;
} {
  const { org, until } = params;
  return {
    org: typeof org === "string" && ID.test(org) ? org : null,
    until:
      typeof until === "string" && WHEN.test(until) && !isNaN(Date.parse(until))
        ? until
        : null,
  };
}
