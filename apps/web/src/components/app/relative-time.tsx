"use client";

import { useSyncExternalStore } from "react";
import { relativeTime } from "@/lib/relative-time";

const FORMAT = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

const subscribe = (tick: () => void) => {
  const timer = setInterval(tick, 30_000);
  return () => clearInterval(timer);
};
/** The reader's clock to the nearest 30 s, so "5 min ago" stays true. 0 on the server, which does not know it. */
const useNow = () =>
  useSyncExternalStore(
    subscribe,
    () => Math.floor(Date.now() / 30_000) * 30_000,
    () => 0,
  );

/** "12 min ago", with the exact time in the tooltip. Until hydration it is the UTC time, as LocalTime is. */
export function RelativeTime({ iso }: { iso: string | null | undefined }) {
  const now = useNow();
  if (!iso) return <span className="text-muted-foreground">Never</span>;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return (
    <time dateTime={iso} title={now ? FORMAT.format(date) : undefined}>
      {now
        ? relativeTime(iso, now)
        : `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`}
    </time>
  );
}
