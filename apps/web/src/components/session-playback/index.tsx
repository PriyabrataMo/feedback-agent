"use client";

import "rrweb/dist/style.css";
import type { Replayer } from "rrweb";
import { Pause, Play } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { TabList, TabPanel, type TabItem } from "@/components/app/tabs";
import { Button } from "@/components/ui/button";
import type { TranscriptSegment } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ConsoleList, NetworkList, TranscriptList } from "./lists";
import {
  buildTimeline,
  formatTime,
  isReplayable,
  sanitizeEvents,
  type PageContext,
  type ReplayEvent,
} from "./timeline";
import { PRIVACY_STYLES } from "./privacy-styles";

type Props = {
  sessionId: string;
  startedAt: string;
  eventsUrl: string;
  mediaUrl: string | null;
  transcript: TranscriptSegment[];
  context: PageContext;
  /** What the Summary and Details tabs hold (the page knows them; the player does not). */
  summary: React.ReactNode;
  details: React.ReactNode;
  /** The Comments tab: given the playhead, so a comment can be pinned to the moment and clicked to seek there. */
  comments?: React.ComponentType<Playhead>;
  commentCount?: number;
  /** A moment to open at (`?t=` on a comment's link), in milliseconds from the start. */
  startAtMs?: number | null;
};

export type Playhead = {
  currentMs: number;
  playing: boolean;
  canSeek: boolean;
  onJump: (ms: number, play: boolean) => void;
};

type Load =
  | { state: "loading" }
  | { state: "error"; message: string }
  | { state: "empty" }
  | { state: "ready" };

type TabId =
  "summary" | "transcript" | "console" | "network" | "comments" | "details";

const SPEEDS = [0.5, 1, 2, 4] as const;
const DEFAULT_VIEWPORT = { width: 1100, height: 800 };

export function SessionPlayback({
  sessionId,
  startedAt,
  eventsUrl,
  mediaUrl,
  transcript,
  context,
  summary,
  details,
  comments: Comments,
  commentCount = 0,
  startAtMs = null,
}: Props) {
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [events, setEvents] = useState<ReplayEvent[]>([]);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<number>(1);
  const [currentMs, setCurrentMs] = useState(0);
  const [totalMs, setTotalMs] = useState(0);
  const [viewport, setViewport] = useState(DEFAULT_VIEWPORT);
  const [frameWidth, setFrameWidth] = useState(0);
  const [videoError, setVideoError] = useState(false);
  // The events are loaded ("ready") a moment before the Replayer exists; a line or a key needs the Replayer.
  const [mounted, setMounted] = useState(false);
  const [view, setView] = useState<"replay" | "video">("replay");
  const [tab, setTab] = useState<TabId>(
    startAtMs !== null && Comments
      ? "comments"
      : transcript.length > 0
        ? "transcript"
        : "summary",
  );
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [maxHeight, setMaxHeight] = useState(480);

  const replayerRef = useRef<Replayer | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const playerRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const playingRef = useRef(false);
  const speedRef = useRef(1);
  const fixingVideoRef = useRef(false);
  const pendingVideoRef = useRef<number | null>(null);

  // ---- fetch events (through the same-origin BFF route). The page keys this
  // component by session id, so initial state "loading" is the only reset needed. ----
  useEffect(() => {
    const ctrl = new AbortController();
    fetch(eventsUrl, { signal: ctrl.signal, cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error(`Events request failed (${res.status})`);
        const clean = sanitizeEvents(await res.json());
        setEvents(clean);
        setLoad(isReplayable(clean) ? { state: "ready" } : { state: "empty" });
      })
      .catch((err: unknown) => {
        if (ctrl.signal.aborted) return;
        setLoad({
          state: "error",
          message:
            err instanceof Error ? err.message : "Could not load replay events",
        });
      });
    return () => ctrl.abort();
  }, [eventsUrl]);

  // Replay time 0 is the first event; without events fall back to the session start (same browser clock in practice).
  const t0 = useMemo(
    () =>
      events.length > 0
        ? events.reduce((min, e) => Math.min(min, e.timestamp), Infinity)
        : Date.parse(startedAt) || 0,
    [events, startedAt],
  );
  const timeline = useMemo(
    () => buildTimeline(events, context, t0),
    [events, context, t0],
  );

  // ---- mount the Replayer once events are ready ----
  useEffect(() => {
    if (load.state !== "ready" || !rootRef.current) return;
    const root = rootRef.current;
    let cancelled = false;
    let raf = 0;
    let replayer: Replayer | null = null;

    (async () => {
      try {
        const { Replayer } = await import("rrweb");
        if (cancelled) return;
        replayer = new Replayer(
          events as ConstructorParameters<typeof Replayer>[0],
          {
            root,
            speed: speedRef.current,
            // Masked inputs and blocked elements are already neutralised at record time; never let a replay
            // warning (unknown node, failed style rule) surface as a console error.
            showWarning: false,
            insertStyleRules: PRIVACY_STYLES,
            showDebug: false,
            mouseTail: { strokeStyle: "#ef4444" },
            triggerFocus: false,
            liveMode: false,
          },
        );
        replayerRef.current = replayer;
        setMounted(true);
        const meta = replayer.getMetaData();
        setTotalMs(meta.totalTime);
        const first = events.find((e) => e.type === 4);
        const d = first?.data as
          { width?: number; height?: number } | undefined;
        if (d?.width && d?.height)
          setViewport({ width: d.width, height: d.height });
        replayer.on("resize", (dim) => {
          const r = dim as { width: number; height: number };
          if (r.width > 0 && r.height > 0)
            setViewport({ width: r.width, height: r.height });
        });
        replayer.on("finish", () => {
          playingRef.current = false;
          setPlaying(false);
          setCurrentMs(replayer?.getMetaData().totalTime ?? 0);
        });
        replayer.iframe.title = "Replay of the user's page";
        replayer.iframe.tabIndex = -1;
        replayer.pause(0); // render the first snapshot without starting
        setCurrentMs(0);

        let last = -1;
        const tick = () => {
          if (replayer && playingRef.current) {
            const t = Math.round(replayer.getCurrentTime());
            if (Math.floor(t / 100) !== last) {
              last = Math.floor(t / 100);
              setCurrentMs(t);
            }
          }
          raf = requestAnimationFrame(tick);
        };
        raf = requestAnimationFrame(tick);
      } catch (err) {
        if (!cancelled)
          setLoad({
            state: "error",
            message:
              err instanceof Error ? err.message : "Replay failed to start",
          });
      }
    })();

    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
      try {
        replayer?.destroy();
      } catch {
        /* already torn down */
      }
      replayerRef.current = null;
      setMounted(false);
      root.replaceChildren();
      playingRef.current = false;
      setPlaying(false);
    };
  }, [load.state, events]);

  // ---- fit the fixed-size replay viewport to the box: its width, and about 60% of the screen's height ----
  useEffect(() => {
    const el = frameRef.current;
    if (!el) return;
    const measure = () => {
      setFrameWidth(el.clientWidth);
      setMaxHeight(Math.round(window.innerHeight * 0.6));
    };
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    window.addEventListener("resize", measure);
    measure();
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [load.state]);
  const scale =
    frameWidth > 0
      ? Math.min(frameWidth / viewport.width, maxHeight / viewport.height)
      : 1;

  // ---- transport ----
  const syncVideo = useCallback((ms: number, play: boolean | null) => {
    const v = videoRef.current;
    if (!v) return;
    if (fixingVideoRef.current) {
      // Duration probe in progress: remember the wish, apply it when the probe finishes.
      if (Number.isFinite(ms)) pendingVideoRef.current = ms / 1000;
      if (play === true) void v.play().catch(() => undefined);
      return;
    }
    if (Number.isFinite(ms)) v.currentTime = ms / 1000;
    if (play === true) void v.play().catch(() => undefined);
    if (play === false) v.pause();
  }, []);

  const startAt = useCallback(
    (ms: number) => {
      const r = replayerRef.current;
      if (!r) return;
      r.play(ms);
      playingRef.current = true;
      setPlaying(true);
      setCurrentMs(ms);
      syncVideo(ms, true);
    },
    [syncVideo],
  );

  const pause = useCallback(() => {
    const r = replayerRef.current;
    if (!r) return;
    const t = r.getCurrentTime();
    r.pause();
    playingRef.current = false;
    setPlaying(false);
    setCurrentMs(Math.round(t));
    syncVideo(NaN, false);
  }, [syncVideo]);

  const seek = useCallback(
    (ms: number, opts?: { autoplay?: boolean }) => {
      const target = Math.max(0, ms);
      const r = replayerRef.current;
      if (!r) {
        syncVideo(target, opts?.autoplay ? true : null); // no replay: video-only seek
        return;
      }
      const clamped = Math.min(target, r.getMetaData().totalTime);
      if (playingRef.current || opts?.autoplay) {
        startAt(clamped);
      } else {
        r.pause(clamped);
        setCurrentMs(Math.round(clamped));
        syncVideo(clamped, null);
      }
    },
    [startAt, syncVideo],
  );

  const togglePlay = () => {
    if (playingRef.current) return pause();
    const at = currentMs >= totalMs - 50 ? 0 : currentMs;
    startAt(at);
  };

  const changeSpeed = (s: number) => {
    speedRef.current = s;
    setSpeed(s);
    replayerRef.current?.setConfig({ speed: s });
    if (videoRef.current) videoRef.current.playbackRate = s;
  };

  // ---- recorded video <-> replay sync (the native controls also drive the replay) ----
  const onVideoPlay = () => {
    const v = videoRef.current;
    if (v && replayerRef.current && !playingRef.current)
      startAt(v.currentTime * 1000);
  };
  const onVideoPause = () => {
    const v = videoRef.current;
    if (v && playingRef.current && !v.ended) pause();
  };
  const onVideoSeeked = () => {
    const v = videoRef.current;
    const r = replayerRef.current;
    if (!v || !r || fixingVideoRef.current) return;
    const ms = v.currentTime * 1000;
    if (Math.abs(ms - r.getCurrentTime()) > 400) {
      if (playingRef.current) r.play(ms);
      else r.pause(ms);
      setCurrentMs(Math.round(ms));
    }
  };
  const fixVideoDuration = useCallback(() => {
    // MediaRecorder WebM has no duration header: force the browser to compute it so seeking works.
    const v = videoRef.current;
    if (!v || v.duration !== Infinity || fixingVideoRef.current) return;
    fixingVideoRef.current = true; // these seeks must not move the replay
    pendingVideoRef.current = null;
    const finish = () => {
      clearTimeout(timer);
      v.removeEventListener("seeked", onSeeked);
      fixingVideoRef.current = false;
    };
    let target = 0;
    const onSeeked = () => {
      if (Math.abs(v.currentTime - target) < 0.5) finish(); // the restore seek, not the 1e101 probe
    };
    v.addEventListener("seeked", onSeeked);
    v.addEventListener(
      "durationchange",
      () => {
        target = pendingVideoRef.current ?? 0;
        v.currentTime = target;
      },
      { once: true },
    );
    v.currentTime = 1e101;
    const timer = setTimeout(finish, 3000); // never stay stuck if the browser skips an event
  }, []);
  // The server-rendered <video> may have loaded its metadata before hydration attached onLoadedMetadata.
  useEffect(() => {
    if (videoRef.current && videoRef.current.readyState >= 1)
      fixVideoDuration();
  }, [fixVideoDuration, mediaUrl]);

  // ---- derived ----
  const heightPx = viewport.height * scale;
  const ready = load.state === "ready";
  const hasReplay = ready && mounted;
  // With no replay to show, the video is the player, and its own controls are the transport.
  const noReplay = load.state === "empty" || load.state === "error";
  // A line moves the replay and the video together, so it waits for the replay (or for there to be none).
  const canSeek = hasReplay || (noReplay && mediaUrl !== null);
  const shown = mediaUrl && (view === "video" || noReplay) ? "video" : "replay";
  const nativeControls = mediaUrl !== null && noReplay;
  const consoleCount = timeline.filter((t) =>
    ["navigation", "console-log", "console-error"].includes(t.kind),
  ).length;
  const networkCount = timeline.length - consoleCount;
  const tabs: TabItem<TabId>[] = [
    { id: "summary", label: "Summary" },
    { id: "transcript", label: "Transcript", count: transcript.length },
    { id: "console", label: "Console", count: consoleCount },
    { id: "network", label: "Network", count: networkCount },
    ...(Comments
      ? [{ id: "comments" as const, label: "Comments", count: commentCount }]
      : []),
    { id: "details", label: "Details" },
  ];

  // A line in a list moves the player. When the lists sit below it (narrow screens), bring it back into view.
  const jump = (ms: number, play: boolean) => {
    seek(ms, { autoplay: play });
    if (!window.matchMedia("(min-width: 1280px)").matches)
      playerRef.current?.scrollIntoView({
        block: "nearest",
        behavior: "smooth",
      });
  };
  const playhead: Playhead = { currentMs, playing, canSeek, onJump: jump };

  // A link to a moment (`?t=`) seeks there once, as soon as the player can.
  const openedAtRef = useRef(false);
  useEffect(() => {
    if (openedAtRef.current || startAtMs === null || !canSeek) return;
    if (!mounted && mediaUrl === null) return;
    openedAtRef.current = true;
    seek(startAtMs);
  }, [startAtMs, canSeek, mounted, mediaUrl, seek]);

  // Space plays and pauses, the arrow keys skip 5 s: while the picture itself has focus.
  function onPlayerKey(event: React.KeyboardEvent) {
    if (event.target !== event.currentTarget || !hasReplay) return;
    if (event.key === " ") togglePlay();
    else if (event.key === "ArrowRight") seek(currentMs + 5000);
    else if (event.key === "ArrowLeft") seek(currentMs - 5000);
    else return;
    event.preventDefault();
  }

  return (
    <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,5fr)_minmax(0,4fr)]">
      <div ref={playerRef} className="min-w-0 xl:sticky xl:top-[4.5rem]">
        <div className="space-y-3 rounded-card border border-border bg-card p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            {mediaUrl ? (
              <div
                role="group"
                aria-label="What to play"
                className="inline-flex rounded-md border border-border p-0.5"
              >
                {(["replay", "video"] as const).map((id) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={shown === id}
                    disabled={id === "replay" && noReplay}
                    onClick={() => setView(id)}
                    className={cn(
                      "rounded-[3px] px-3 py-1 text-sm font-semibold outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
                      shown === id
                        ? "bg-primary text-primary-foreground"
                        : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {id === "replay" ? "Replay" : "Video"}
                  </button>
                ))}
              </div>
            ) : (
              <h2 className="text-lg font-semibold">Replay</h2>
            )}
            <p className="text-sm text-muted-foreground">
              {shown === "replay"
                ? "Form fields, card numbers and private content are hidden."
                : "Tab video and microphone audio as captured."}
            </p>
          </div>

          <div
            tabIndex={0}
            role="group"
            aria-label="Player. Space plays or pauses; the arrow keys skip 5 seconds."
            onKeyDown={onPlayerKey}
            className="rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <div
              ref={frameRef}
              className={cn(
                "relative w-full overflow-hidden rounded-md border bg-muted",
                shown !== "replay" && "hidden",
              )}
              style={{ height: ready ? heightPx : 240 }}
              aria-busy={load.state === "loading"}
            >
              <div
                ref={rootRef}
                className="absolute top-0 origin-top-left [&_iframe]:pointer-events-none"
                style={{
                  transform: `scale(${scale})`,
                  left: Math.max(0, (frameWidth - viewport.width * scale) / 2),
                  width: viewport.width,
                  height: viewport.height,
                }}
                hidden={!ready}
              />
              {!hasReplay && (
                <div
                  className="absolute inset-0 flex items-center justify-center p-6 text-center text-sm text-muted-foreground"
                  role={load.state === "error" ? "alert" : "status"}
                >
                  {(load.state === "loading" || (ready && !mounted)) &&
                    "Loading replay events…"}
                  {load.state === "empty" &&
                    "No replay was recorded for this session. The transcript and the recording, if any, still show what happened."}
                  {load.state === "error" &&
                    `Replay unavailable: ${load.message}`}
                </div>
              )}
            </div>
            {mediaUrl &&
              (videoError ? (
                <p
                  role="alert"
                  className={cn(
                    "text-sm text-muted-foreground",
                    shown !== "video" && "hidden",
                  )}
                >
                  The recording could not be loaded.
                </p>
              ) : (
                <video
                  ref={videoRef}
                  controls={nativeControls}
                  preload="metadata"
                  className={cn(
                    "max-h-[60vh] w-full rounded-md border bg-black",
                    shown !== "video" && "hidden",
                  )}
                  src={mediaUrl}
                  aria-label={`Screen recording of session ${sessionId}`}
                  onLoadedMetadata={fixVideoDuration}
                  onPlay={onVideoPlay}
                  onPause={onVideoPause}
                  onSeeked={onVideoSeeked}
                  onError={() => setVideoError(true)}
                />
              ))}
            {!mediaUrl && (
              <p className="mt-2 text-sm text-muted-foreground">
                No screen recording was uploaded for this session.
              </p>
            )}
          </div>

          {!nativeControls && (
            <div
              className="flex flex-wrap items-center gap-3"
              role="group"
              aria-label="Replay controls"
            >
              <Button
                size="sm"
                onClick={togglePlay}
                disabled={!hasReplay}
                // Named for what it plays: the replay, or the recording when the Video tab is on.
                aria-label={`${playing ? "Pause" : "Play"} ${shown}`}
              >
                {playing ? <Pause aria-hidden /> : <Play aria-hidden />}
                {playing ? "Pause" : "Play"}
              </Button>
              <span className="font-mono text-xs tabular-nums" aria-hidden>
                {formatTime(currentMs)} / {formatTime(totalMs)}
              </span>
              <input
                type="range"
                // h-6: a 24 px tall target (WCAG 2.5.8); the track is drawn at its usual size in the middle.
                className="h-6 min-w-32 flex-1 accent-primary disabled:opacity-50"
                min={0}
                max={Math.max(totalMs, 1)}
                step={100}
                value={Math.min(currentMs, Math.max(totalMs, 1))}
                disabled={!hasReplay}
                onChange={(e) => seek(Number(e.target.value))}
                aria-label="Replay position"
                aria-valuetext={`${formatTime(currentMs)} of ${formatTime(totalMs)}`}
              />
              <div
                className="flex items-center gap-1"
                role="group"
                aria-label="Playback speed"
              >
                {SPEEDS.map((s) => (
                  <Button
                    key={s}
                    size="xs"
                    variant={speed === s ? "default" : "outline"}
                    aria-pressed={speed === s}
                    disabled={!hasReplay}
                    onClick={() => changeSpeed(s)}
                  >
                    {s}×
                  </Button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="min-w-0 rounded-card border border-border bg-card">
        <TabList
          label="Report"
          tabs={tabs}
          value={tab}
          onChange={setTab}
          className="px-2"
        />
        <TabPanel id={tab} className="p-4">
          {tab === "summary" && <div className="space-y-6">{summary}</div>}
          {tab === "transcript" && (
            <TranscriptList transcript={transcript} {...playhead} />
          )}
          {tab === "console" && (
            <ConsoleList
              timeline={timeline}
              errorsOnly={errorsOnly}
              onErrorsOnly={setErrorsOnly}
              {...playhead}
            />
          )}
          {tab === "network" && (
            <NetworkList
              timeline={timeline}
              errorsOnly={errorsOnly}
              onErrorsOnly={setErrorsOnly}
              {...playhead}
            />
          )}
          {tab === "comments" && Comments && <Comments {...playhead} />}
          {tab === "details" && <div className="space-y-6">{details}</div>}
        </TabPanel>
      </div>
    </div>
  );
}
