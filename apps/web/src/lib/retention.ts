/**
 * An organisation's data lifecycle as the settings page shows it: how long its sessions are kept, and what
 * deleting the organisation does (apps/api, `GET /api/v1/orgs/{org}/retention`).
 */
export type Retention = {
  /** Days a session is kept: the organisation's own setting, or the platform's default. */
  retentionDays: number;
  /** Whether `retentionDays` is the organisation's own setting rather than the default. */
  custom: boolean;
  default: number;
  min: number;
  max: number;
  /** Days between a deletion being asked for and the data being erased. The API decides it, so no screen says its own. */
  deletionGraceDays: number;
};

export const plural = (count: number, word: string) =>
  `${count} ${word}${count === 1 ? "" : "s"}`;

/** What the retention field holds, as a number of days within the range the API allows, or why it is not one. */
export function parseDays(
  text: string,
  { min, max }: Pick<Retention, "min" | "max">,
): { ok: true; days: number } | { ok: false; error: string } {
  const trimmed = text.trim();
  // Digits only: a number input also hands over "7.5", "1e2", "-3" and "", none of which is a number of days.
  const days = /^\d{1,4}$/.test(trimmed) ? Number(trimmed) : NaN;
  if (!Number.isInteger(days) || days < min || days > max) {
    return {
      ok: false,
      error: `Enter a whole number of days from ${min} to ${max}.`,
    };
  }
  return { ok: true, days };
}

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
