import { sessionProblem } from "./calls";
import { SEND_FAILED_MESSAGE, SESSION_GONE_MESSAGE } from "./messages";
import type {
  EndPayload,
  EndReason,
  SessionOutcome,
  SessionStatus,
} from "./types";

/** The reporter is warned this long before the session cap. */
export const WARN_BEFORE_CAP_SECONDS = 30;

type Timers = {
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (id: never) => void;
};

// Wrapped, not passed bare: the browser's timers throw "Illegal invocation" when called as methods of another object.
const browserTimers: Timers = {
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (id) => clearTimeout(id as number),
};

/**
 * Starts the session's clock: a warning `WARN_BEFORE_CAP_SECONDS` before the cap (at once, with a shorter count, when
 * the cap is shorter than that) and the timeout itself at the cap. Returns a function that cancels both.
 */
export function scheduleCap(
  maxSessionSeconds: number,
  handlers: { onWarning: (secondsLeft: number) => void; onTimeout: () => void },
  timers: Timers = browserTimers,
): () => void {
  const secondsLeft = Math.min(WARN_BEFORE_CAP_SECONDS, maxSessionSeconds);
  const warnAfterMs = Math.max(
    0,
    (maxSessionSeconds - WARN_BEFORE_CAP_SECONDS) * 1000,
  );
  const warn = timers.setTimeout(
    () => handlers.onWarning(secondsLeft),
    warnAfterMs,
  );
  const cap = timers.setTimeout(handlers.onTimeout, maxSessionSeconds * 1000);
  return () => {
    timers.clearTimeout(warn as never);
    timers.clearTimeout(cap as never);
  };
}

/**
 * - starting: the create request is in flight, there is no server session yet
 * - live: the session exists and is recording
 * - ending: capture is stopped and the /end payload is kept; the server has not acknowledged it
 * - send-failed: /end ran out of retries; the payload is still kept so it can be sent again
 * - closed: nothing is left to send (sent, cancelled, abandoned)
 */
export type LifecycleState =
  "starting" | "live" | "ending" | "send-failed" | "closed";

/** The effects the lifecycle drives, so the rules below can be tested without a browser. */
export type LifecycleDeps = {
  /** Stops the recorder, the tracks and every timer. `discard` skips the final chunk. Idempotent. */
  stopCapture: (discard: boolean) => Promise<void>;
  /** Waits (bounded) for queued uploads and replay events to be sent. */
  drain: () => Promise<void>;
  buildPayload: (reason: EndReason) => EndPayload;
  /** POST /end with its retries; rejects once they run out. */
  sendEnd: (payload: EndPayload) => Promise<void>;
  /** POST /cancel with its retries. */
  sendCancel: () => Promise<void>;
  /** Fire-and-forget copy of /end for a page that is going away. */
  beacon: (payload: EndPayload) => void;
  abortCreate: () => void;
  uploadFailures: () => number;
  onStatus: (status: SessionStatus) => void;
  onFinish: (outcome: SessionOutcome) => void;
  /** Nothing can be sent any more (the state became `closed`). */
  onSettled?: () => void;
  log?: (message: string) => void;
};

export type Lifecycle = {
  readonly state: LifecycleState;
  /** Still recording (or about to): the agent and the timers should keep going. */
  isActive: () => boolean;
  /** The server answered /sessions. False means the session was cancelled meanwhile and the caller must discard it. */
  created: (sessionId: string) => boolean;
  /** Idempotent: the first reason wins and later calls get the same promise. */
  end: (reason: EndReason) => Promise<void>;
  cancel: () => Promise<void>;
  /** Stops recording, ends the session with reason "error" and reports `message`. */
  fail: (message: string) => Promise<void>;
  /** Sends the kept /end payload again after a `send-failed` outcome. */
  retry: () => Promise<void>;
  /** The page is going away: best-effort beacon for a session whose end the server has not acknowledged. */
  unload: () => void;
};

export function createLifecycle(deps: LifecycleDeps): Lifecycle {
  let state: LifecycleState = "starting";
  let sessionId = "";
  let reason: EndReason | null = null;
  let payload: EndPayload | null = null;
  let endPromise: Promise<void> | null = null;

  const log = (message: string) => deps.log?.(message);
  const settle = () => {
    state = "closed";
    deps.onSettled?.();
  };

  /** One /end attempt (with the retries inside `sendEnd`). The outcome decides the next state. */
  async function send(): Promise<void> {
    try {
      await deps.sendEnd(payload!);
    } catch (error) {
      const problem = sessionProblem(error);
      log(`end failed: ${error instanceof Error ? error.message : error}`);
      if (problem === "closed") return sent(); // the server had already closed it (for example at its cap)
      if (problem === "gone") {
        settle();
        if (reason !== "error")
          deps.onFinish({ kind: "error", message: SESSION_GONE_MESSAGE });
        return;
      }
      state = "send-failed";
      if (reason !== "error")
        deps.onFinish({
          kind: "send-failed",
          sessionId,
          message: SEND_FAILED_MESSAGE,
        });
      return;
    }
    sent();
  }

  function sent() {
    const endReason = reason!;
    settle();
    // An "error" end was reported when it started; its acknowledgement changes nothing for the reporter.
    if (endReason !== "error")
      deps.onFinish({
        kind: "sent",
        sessionId,
        endReason,
        uploadFailures: deps.uploadFailures(),
      });
  }

  /** Before the server has a session there is nothing to send or discard. */
  async function abandon(outcome: SessionOutcome): Promise<void> {
    settle();
    deps.abortCreate();
    const stopped = deps.stopCapture(true);
    deps.onFinish(outcome);
    await stopped;
  }

  const lifecycle: Lifecycle = {
    get state() {
      return state;
    },

    isActive: () => state === "starting" || state === "live",

    created(id) {
      if (state !== "starting") return false;
      sessionId = id;
      state = "live";
      return true;
    },

    end(endReason) {
      if (endPromise) return endPromise;
      if (state === "starting") return abandon({ kind: "cancelled" });
      if (state !== "live") return Promise.resolve();
      reason = endReason;
      payload = deps.buildPayload(endReason);
      state = "ending";
      log(`ending session ${sessionId}: ${endReason}`);
      endPromise = (async () => {
        deps.onStatus("uploading");
        await deps.stopCapture(false);
        await deps.drain();
        await send();
      })();
      return endPromise;
    },

    async cancel() {
      if (state === "starting") return abandon({ kind: "cancelled" });
      // Once an end has started the server may already hold the finished report: it is no longer ours to discard.
      if (state !== "live") return;
      settle();
      const stopped = deps.stopCapture(true);
      deps.onFinish({ kind: "cancelled" });
      await stopped;
      try {
        await deps.sendCancel();
      } catch (error) {
        log(`cancel failed: ${error instanceof Error ? error.message : error}`);
      }
    },

    fail(message) {
      if (state === "starting") return abandon({ kind: "error", message });
      if (state !== "live") return Promise.resolve();
      reason = "error";
      payload = deps.buildPayload("error");
      state = "ending";
      log(`failing session ${sessionId}: ${message}`);
      endPromise = (async () => {
        await deps.stopCapture(false);
        deps.onFinish({ kind: "error", message });
        await deps.drain();
        await send();
      })();
      return endPromise;
    },

    retry() {
      if (state !== "send-failed" || reason === "error")
        return endPromise ?? Promise.resolve();
      state = "ending";
      endPromise = (async () => {
        deps.onStatus("uploading");
        await send();
      })();
      return endPromise;
    },

    unload() {
      if (state === "live") {
        reason = "page-unload";
        payload = deps.buildPayload("page-unload");
        state = "ending";
        deps.beacon(payload);
      } else if ((state === "ending" || state === "send-failed") && payload) {
        deps.beacon(payload);
      }
    },
  };
  return lifecycle;
}
