"use client";

const FORMAT = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});
const DATE_ONLY = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

/** A timestamp in the reader's own time zone (the server does not know it, hence the suppression). */
export function LocalTime({
  iso,
  dateOnly = false,
}: {
  iso: string | null | undefined;
  dateOnly?: boolean;
}) {
  if (!iso) return <span className="text-muted-foreground">Never</span>;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return (
    <time dateTime={iso} suppressHydrationWarning>
      {(dateOnly ? DATE_ONLY : FORMAT).format(date)}
    </time>
  );
}
