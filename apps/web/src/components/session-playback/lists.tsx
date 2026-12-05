"use client";

import { AlertTriangle, Globe, TerminalSquare } from "lucide-react";
import { useEffect, useId, useMemo, useRef } from "react";
import { cn } from "@/lib/cn";
import type { TranscriptSegment } from "@/lib/api";
import {
  activeIndex,
  formatTime,
  type TimelineItem,
  type TimelineKind,
} from "./timeline";

type Playhead = {
  currentMs: number;
  playing: boolean;
  canSeek: boolean;
  /** Move the player to a moment; `play` starts it from there. */
  onJump: (ms: number, play: boolean) => void;
};

/** While playing, keeps the row at the playhead inside its own scrolling list. It never moves the page. */
function useFollow(
  list: React.RefObject<HTMLElement | null>,
  index: number,
  on: boolean,
) {
  useEffect(() => {
    const box = list.current;
    const row = box?.children[index] as HTMLElement | undefined;
    if (!on || !box || !row) return;
    const bottom = row.offsetTop + row.offsetHeight;
    if (row.offsetTop < box.scrollTop) box.scrollTo({ top: row.offsetTop - 8 });
    else if (bottom > box.scrollTop + box.clientHeight)
      box.scrollTo({ top: bottom - box.clientHeight + 8 });
  }, [list, index, on]);
}

const LIST =
  "relative max-h-[28rem] space-y-1 overflow-auto xl:max-h-[calc(100vh-15rem)]";
const ROW =
  "flex w-full gap-2 rounded-md px-2 py-1.5 text-left text-sm outline-none transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:hover:bg-transparent";
const TIME =
  "w-10 shrink-0 font-mono text-xs tabular-nums text-muted-foreground";

const HINT: Record<TimelineKind | "transcript", string> = {
  transcript: "Jump to this moment.",
  navigation: "Page load. Jump to this moment.",
  "console-log": "Console. Jump to this moment.",
  "console-error": "Console. Jump to this moment.",
  "network-request": "Request. Jump to this moment.",
  "failed-request": "Failed request. Jump to this moment.",
};

/**
 * A row is named by exactly what it shows, so speech input can say it (WCAG 2.5.3). What its icon or colour
 * says, and what a click does, is its description, read from these hidden lines.
 */
function useHints() {
  const id = useId();
  return {
    hint: (key: keyof typeof HINT) => `${id}-${key}`,
    hints: Object.entries(HINT).map(([key, text]) => (
      <span key={key} id={`${id}-${key}`} hidden>
        {text}
      </span>
    )),
  };
}

const Empty = ({ children }: { children: React.ReactNode }) => (
  <p className="py-6 text-center text-sm text-muted-foreground">{children}</p>
);

export function TranscriptList({
  transcript,
  ...head
}: { transcript: TranscriptSegment[] } & Playhead) {
  const list = useRef<HTMLOListElement>(null);
  const { hint, hints } = useHints();
  const active = activeIndex(
    transcript.map((t) => t.at),
    head.currentMs,
  );
  useFollow(list, active, head.playing);
  if (transcript.length === 0) return <Empty>No transcript captured.</Empty>;
  return (
    <>
      {hints}
      <ol ref={list} className={LIST} aria-label="Transcript">
        {transcript.map((t, i) => (
          <li key={i}>
            <button
              type="button"
              disabled={!head.canSeek}
              onClick={() => head.onJump(t.at, true)}
              aria-current={i === active ? "true" : undefined}
              aria-describedby={hint("transcript")}
              className={cn(ROW, i === active && "bg-muted")}
            >
              <span className={TIME}>{formatTime(t.at)}</span>
              <span>
                <strong>{t.role === "agent" ? "Agent" : "User"}</strong>{" "}
                {t.text}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </>
  );
}

const ICON: Record<TimelineKind, { icon: typeof Globe; tone: string }> = {
  navigation: { icon: Globe, tone: "text-sky-700 dark:text-sky-400" },
  "console-log": { icon: TerminalSquare, tone: "text-muted-foreground" },
  "console-error": { icon: TerminalSquare, tone: "text-destructive" },
  "network-request": { icon: Globe, tone: "text-blue-700 dark:text-blue-400" },
  "failed-request": {
    icon: AlertTriangle,
    tone: "text-amber-700 dark:text-amber-400",
  },
};

function ErrorsOnly({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <label className="flex w-fit cursor-pointer items-center gap-2 text-sm font-semibold">
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="size-4 accent-primary"
      />
      Errors only
    </label>
  );
}

const CONSOLE_KINDS: TimelineKind[] = [
  "navigation",
  "console-log",
  "console-error",
];

/** Page loads and console output. */
export function ConsoleList({
  timeline,
  errorsOnly,
  onErrorsOnly,
  ...head
}: {
  timeline: TimelineItem[];
  errorsOnly: boolean;
  onErrorsOnly: (on: boolean) => void;
} & Playhead) {
  const list = useRef<HTMLOListElement>(null);
  const { hint, hints } = useHints();
  const items = useMemo(
    () =>
      timeline.filter((item) =>
        errorsOnly
          ? item.kind === "console-error"
          : CONSOLE_KINDS.includes(item.kind),
      ),
    [timeline, errorsOnly],
  );
  const active = activeIndex(
    items.map((i) => i.offset),
    head.currentMs,
  );
  useFollow(list, active, head.playing);
  return (
    <div className="space-y-3">
      {hints}
      <ErrorsOnly checked={errorsOnly} onChange={onErrorsOnly} />
      {items.length === 0 ? (
        <Empty>
          {errorsOnly
            ? "No console errors during the report."
            : "This page logged nothing during the report."}
        </Empty>
      ) : (
        <ol ref={list} className={LIST} aria-label="Console">
          {items.map((item, i) => {
            const { icon: Icon, tone } = ICON[item.kind];
            return (
              <li key={i}>
                <button
                  type="button"
                  disabled={!head.canSeek}
                  onClick={() => head.onJump(item.offset, false)}
                  aria-current={i === active ? "true" : undefined}
                  aria-describedby={hint(item.kind)}
                  className={cn(ROW, "items-start", i === active && "bg-muted")}
                >
                  <span className={cn(TIME, "pt-0.5")}>
                    {formatTime(item.offset)}
                  </span>
                  <Icon
                    aria-hidden
                    className={cn("mt-0.5 size-4 shrink-0", tone)}
                  />
                  <span className="min-w-0">
                    <span className="block font-mono text-[13px] [overflow-wrap:anywhere]">
                      {item.title}
                    </span>
                    {item.detail && (
                      <span className="text-xs text-muted-foreground">
                        {item.detail}
                      </span>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}

const statusText = (item: TimelineItem) => {
  const status = item.request?.status ?? 0;
  return status
    ? String(status)
    : item.kind === "failed-request"
      ? "Error"
      : "—";
};

/** Requests, with the status in a column of its own. */
export function NetworkList({
  timeline,
  errorsOnly,
  onErrorsOnly,
  ...head
}: {
  timeline: TimelineItem[];
  errorsOnly: boolean;
  onErrorsOnly: (on: boolean) => void;
} & Playhead) {
  const list = useRef<HTMLOListElement>(null);
  const { hint, hints } = useHints();
  const items = useMemo(
    () =>
      timeline.filter((item) =>
        errorsOnly
          ? item.kind === "failed-request"
          : item.kind === "network-request" || item.kind === "failed-request",
      ),
    [timeline, errorsOnly],
  );
  const active = activeIndex(
    items.map((i) => i.offset),
    head.currentMs,
  );
  useFollow(list, active, head.playing);
  const grid = "grid grid-cols-[2.5rem_3.25rem_minmax(0,1fr)_3rem_4rem] gap-2";
  return (
    <div className="space-y-3">
      {hints}
      <ErrorsOnly checked={errorsOnly} onChange={onErrorsOnly} />
      {items.length === 0 ? (
        <Empty>
          {errorsOnly
            ? "No failed requests during the report."
            : "No requests during the report."}
        </Empty>
      ) : (
        <>
          <div
            aria-hidden
            className={cn(
              grid,
              "px-2 text-xs font-semibold text-muted-foreground",
            )}
          >
            <span>Time</span>
            <span>Method</span>
            <span>URL</span>
            <span>Status</span>
            <span className="text-right">Took</span>
          </div>
          <ol ref={list} className={LIST} aria-label="Network">
            {items.map((item, i) => {
              const failed = item.kind === "failed-request";
              return (
                <li key={i}>
                  <button
                    type="button"
                    disabled={!head.canSeek}
                    onClick={() => head.onJump(item.offset, false)}
                    aria-current={i === active ? "true" : undefined}
                    aria-describedby={hint(item.kind)}
                    className={cn(
                      ROW,
                      grid,
                      "items-baseline",
                      i === active && "bg-muted",
                    )}
                  >
                    <span className={TIME}>{formatTime(item.offset)}</span>
                    <span className="font-mono text-xs font-semibold">
                      {item.request?.method}
                    </span>
                    <span
                      className="truncate font-mono text-[13px]"
                      title={item.request?.url}
                    >
                      {item.request?.url}
                    </span>
                    <span
                      className={cn(
                        "font-mono text-xs font-semibold tabular-nums",
                        failed && "text-destructive",
                      )}
                    >
                      {statusText(item)}
                    </span>
                    <span className="text-right font-mono text-xs text-muted-foreground tabular-nums">
                      {item.request?.durationMs === undefined
                        ? "—"
                        : `${item.request.durationMs} ms`}
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
        </>
      )}
    </div>
  );
}
