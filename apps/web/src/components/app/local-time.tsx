"use client";

import { useSyncExternalStore } from "react";

const FORMAT = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});
const DATE_ONLY = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

const noop = () => () => {};

/** A timestamp in the reader's own time zone. The server does not know it, so it renders UTC until hydration. */
export function LocalTime({
  iso,
  dateOnly = false,
}: {
  iso: string | null | undefined;
  dateOnly?: boolean;
}) {
  const hydrated = useSyncExternalStore(
    noop,
    () => true,
    () => false,
  );
  if (!iso) return <span className="text-muted-foreground">Never</span>;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return (
    <time dateTime={iso}>
      {hydrated
        ? (dateOnly ? DATE_ONLY : FORMAT).format(date)
        : `${date
            .toISOString()
            .slice(0, dateOnly ? 10 : 16)
            .replace("T", " ")} UTC`}
    </time>
  );
}
