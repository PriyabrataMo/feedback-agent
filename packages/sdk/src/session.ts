import { EventType, record } from "rrweb";
import { maskVideo } from "./mask-video";
import { maskUrl } from "./nav";
import {
  BLOCK_SELECTOR,
  MASK_INPUT_OPTIONS,
  MASK_TEXT_SELECTOR,
  maskInput,
  redactCardNumbers,
  scrubEvent,
} from "./privacy";
import { connectMock } from "./realtime/mock";
import { connectOpenAI } from "./realtime/openai";
import { relayExchange } from "./realtime/relay";
import { insertByStart } from "./realtime/transcript-times";
import type { RealtimeClient, RealtimeConnector } from "./realtime/types";
import type {
  ClientSessionInfo,
  SessionHandle,
  SessionOptions,
  TranscriptSegment,
} from "./types";

const CHUNK_MS = 5000;
const EVENT_FLUSH_MS = 5000;
const FRAME_CHECK_MS = 1000;
/** Min gap between frames sent to the model; frames are also skipped when the screen hasn't changed. */
const FRAME_MIN_GAP_MS = 4000;
const FRAME_CHANGE_THRESHOLD = 0.04;
const FRAME_WIDTH = 768;
/** How long the agent's greeting may wait for the first screen frame. */
const FIRST_FRAME_WAIT_MS = 2500;
const REQUEST_TIMEOUT_MS = 30_000;
/** How long the final uploads may hold up /end. */
const DRAIN_MS = 30_000;
/** The API refuses an /events body over 1,000,000 bytes. */
const MAX_EVENTS_BYTES = 900_000;
/** Browsers refuse a keepalive body over about 64 KiB. */
const MAX_UNLOAD_BYTES = 60_000;

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
/** Waits `ms`; while the browser knows it is offline, until it is back (looking again every 8 s). */
const waitOnline = (ms: number) =>
  navigator.onLine === false
    ? Promise.race([
        new Promise<void>((r) =>
          addEventListener("online", () => r(), { once: true }),
        ),
        sleep(8000),
      ])
    : sleep(ms);
const bytes = (text: string) => new TextEncoder().encode(text).length;

const CONNECTORS: Record<ClientSessionInfo["provider"], RealtimeConnector> = {
  openai: connectOpenAI,
  mock: connectMock,
};

/** Adds every numeric leaf of `src` into `target`, recursing through nested objects. */
function addNumbers(
  target: Record<string, unknown>,
  src: Record<string, unknown>,
) {
  for (const [k, v] of Object.entries(src)) {
    if (typeof v === "number") target[k] = ((target[k] as number) ?? 0) + v;
    else if (v && typeof v === "object" && !Array.isArray(v)) {
      const child = (target[k] ??= {}) as Record<string, unknown>;
      addNumbers(child, v as Record<string, unknown>);
    }
  }
}

export async function runSession(opts: SessionOptions): Promise<SessionHandle> {
  const { apiBase, publicKey, screen, mic, onStatus } = opts;

  /** `body` is JSON text or a value to serialize. Errors carry the HTTP `status` for the loader's message. */
  const api = async <T>(
    path: string,
    body: unknown,
    init: RequestInit = { signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) },
  ): Promise<T> => {
    const res = await fetch(`${apiBase}/api/v1${path}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Public-Key": publicKey,
      },
      body: typeof body === "string" ? body : JSON.stringify(body),
      ...init,
    });
    if (!res.ok) {
      // The API answers `{"error": "<code>"}`; the loader words the codes a visitor can act on.
      const failure = await res.json().catch(() => null);
      throw Object.assign(new Error(`${path} failed: ${res.status}`), {
        status: res.status,
        code: typeof failure?.error === "string" ? failure.error : undefined,
      });
    }
    return res.json() as Promise<T>;
  };

  onStatus("connecting");
  const created = await api<{
    sessionId: string;
    maxSessionSeconds: number;
    realtime: ClientSessionInfo;
    viewToken?: string;
  }>("/sessions", {
    url: maskUrl(location.href),
    challenge: opts.challenge?.(),
    user: opts.user,
    // What the server cannot see for itself; it reads the browser and OS from the User-Agent.
    env: {
      viewport: { width: innerWidth, height: innerHeight },
      language: navigator.language,
      release: opts.release,
      environment: opts.environment,
    },
  });
  const { sessionId } = created;
  opts.onStarted?.({
    maxSeconds: created.maxSessionSeconds,
    sessionId,
    viewToken: created.viewToken,
  });

  // Stop sharing or a lost mic can come before end() can run (it needs the session set up below, through the
  // agent's handshake): listen from here, a track already over included, and end as soon as it can.
  let stopRequested = false;
  let requestStop = () => {
    stopRequested = true;
  };
  for (const t of [screen.getVideoTracks()[0], mic.getAudioTracks()[0]]) {
    if (t?.readyState === "ended") stopRequested = true;
    else t?.addEventListener("ended", () => requestStop(), { once: true });
  }

  // ---- Recording: masked screen video + mic + agent voice mixed into one stream ------------------
  // The raw tab capture goes only into the masking canvas (mask-video.ts); nothing else reads it.
  const maskAllText = opts.maskAllText === true;
  const masked = maskVideo(screen.getVideoTracks()[0], { maskAllText });
  const audioCtx = new AudioContext();
  const mixDest = audioCtx.createMediaStreamDestination();
  audioCtx.createMediaStreamSource(mic).connect(mixDest);
  const recordStream = new MediaStream([
    ...masked.stream.getVideoTracks(),
    ...mixDest.stream.getAudioTracks(),
  ]);

  const mimeType = [
    "video/webm;codecs=vp8,opus",
    "video/webm",
    "video/mp4",
  ].find((t) => MediaRecorder.isTypeSupported(t));
  const recorder = new MediaRecorder(recordStream, {
    mimeType,
    videoBitsPerSecond: 600_000,
  });

  // Chunks upload strictly in order, with retries; closing the tab loses at most the last chunk.
  let uploadChain: Promise<void> = Promise.resolve();
  let chunkSeq = 0;
  let uploadFailures = 0;
  let unsentChunks = 0;
  let endSent = false; // after /end the API refuses new upload links: the queued chunks are lost
  // The API signs exactly `video/webm` or `video/mp4` (routes/sdk.py), and Content-Type is a signed
  // header on S3: sending the recorder's full type (`video/webm;codecs=vp8,opus`) fails the signature.
  const uploadType = recorder.mimeType.includes("mp4")
    ? "video/mp4"
    : "video/webm";
  // A dropped connection is waited out (the API takes chunks until a minute after the deadline, and end() stops
  // the wait); only an answer counts as a try, and one the API gives for good is not tried again.
  const uploadChunk = async (seq: number, blob: Blob) => {
    for (let attempt = 0, offline = 0; attempt < 3 && !endSent;) {
      try {
        const { url } = await api<{ url: string }>(
          `/sessions/${sessionId}/upload-url`,
          {
            seq,
            contentType: recorder.mimeType,
            // Signed into the URL: S3 refuses a body of any other length. The browser sends the Blob's size.
            size: blob.size,
          },
        );
        const target = url.startsWith("/") ? apiBase + url : url;
        opts.markOwn?.(target);
        const res = await fetch(target, {
          method: "PUT",
          body: blob,
          headers: { "Content-Type": uploadType },
          signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
        });
        if (res.ok) return;
      } catch (err) {
        const { status, name } = err as { status?: number; name?: string };
        // No answer and not our own timeout: the connection is down.
        if (status === undefined && name !== "TimeoutError") {
          await waitOnline(Math.min(500 * 2 ** offline++, 8000));
          continue;
        }
        if (status && [400, 409, 410, 413, 429].includes(status)) break;
      }
      await sleep(500 * 2 ** attempt++);
    }
    uploadFailures++;
  };
  recorder.ondataavailable = (e) => {
    if (e.data.size === 0) return;
    const seq = chunkSeq++;
    unsentChunks++;
    uploadChain = uploadChain.then(() =>
      uploadChunk(seq, e.data).finally(() => unsentChunks--),
    );
  };
  // Transcript times count from here, the same moment the video and the replay start.
  const startedAt = Date.now();
  recorder.start(CHUNK_MS);

  // ---- rrweb replay events, flushed in batches ---------------------------------------------------
  let pendingEvents: unknown[] = [];
  let eventSeq = 0;
  const stopRrweb = record({
    emit: (event) => {
      // The Meta event carries the raw page URL; mask it like every other URL we send.
      if (event.type === EventType.Meta) {
        event.data.href = maskUrl(event.data.href);
      }
      pendingEvents.push(scrubEvent(event, { maskAllText }));
    },
    maskInputOptions: MASK_INPUT_OPTIONS,
    maskInputFn: maskInput,
    blockSelector: BLOCK_SELECTOR,
    // rrweb has no way to unmask text under a masked ancestor, so maskAllText has no opt-out.
    maskTextSelector: maskAllText ? "*" : MASK_TEXT_SELECTOR,
  });
  // SPA route changes show up in the replay as custom events (tag "navigation"); torn down in end().
  const stopNav = opts.subscribeNavigation?.((n) => {
    try {
      record.addCustomEvent("navigation", {
        from: n.from,
        to: n.to,
        title: n.title,
      });
    } catch {
      /* rrweb already stopped */
    }
  });
  // Unlike the rolling page context, custom events preserve every diagnostic emitted during the active session.
  const stopDiagnostics = opts.subscribeDiagnostics?.((diagnostic) => {
    try {
      record.addCustomEvent(`diagnostic:${diagnostic.kind}`, diagnostic.entry);
    } catch {
      /* rrweb already stopped */
    }
  });
  // Sent in batches under the API's body cap: one oversized batch would lose the full snapshot, and the replay with it.
  const flushEvents = async () => {
    const events = pendingEvents;
    pendingEvents = [];
    let batch: string[] = [];
    let size = 0;
    const send = async () => {
      if (batch.length === 0) return;
      const body = `{"seq":${eventSeq++},"events":[${batch.join(",")}]}`;
      batch = [];
      size = 0;
      try {
        await api(`/sessions/${sessionId}/events`, body);
      } catch {
        /* replay is best-effort; the recording is the source of truth */
      }
    };
    for (const event of events) {
      const json = JSON.stringify(event);
      const length = bytes(json) + 1;
      if (size + length > MAX_EVENTS_BYTES) await send();
      batch.push(json);
      size += length;
    }
    await send();
  };
  const eventTimer = setInterval(flushEvents, EVENT_FLUSH_MS);

  // ---- Screen frames for the agent: downscaled, rate-limited, only when the view changed ---------
  // Set up before the agent connects so the very first frame can go out before the greeting.
  // Frames come from the masked canvas, so the agent never sees a covered field either.
  const source = masked.canvas;
  const canvas = document.createElement("canvas");
  const probe = document.createElement("canvas");
  probe.width = 32;
  probe.height = 18;
  let lastProbe: Uint8ClampedArray | null = null;
  let lastFrameAt = 0;

  /** Returns a JPEG data URL if a frame is due and the view changed (or `force`), else null. */
  const grabFrame = (force: boolean): string | null => {
    if (!masked.ready()) return null;
    const pctx = probe.getContext("2d", { willReadFrequently: true })!;
    pctx.drawImage(source, 0, 0, probe.width, probe.height);
    const data = pctx.getImageData(0, 0, probe.width, probe.height).data;
    let changed = 1;
    if (lastProbe) {
      let diff = 0;
      for (let i = 0; i < data.length; i += 4)
        diff += Math.abs(data[i] - lastProbe[i]) / 255;
      changed = diff / (data.length / 4);
    }
    lastProbe = data;
    const due = Date.now() - lastFrameAt >= FRAME_MIN_GAP_MS;
    if (!force && (!due || changed < FRAME_CHANGE_THRESHOLD)) return null;

    canvas.width = FRAME_WIDTH;
    canvas.height = Math.round((FRAME_WIDTH * source.height) / source.width);
    canvas
      .getContext("2d")!
      .drawImage(source, 0, 0, canvas.width, canvas.height);
    lastFrameAt = Date.now();
    return canvas.toDataURL("image/jpeg", 0.6);
  };

  // Resolves with the first decodable frame (or null after a timeout) so the agent sees the screen
  // before it speaks.
  const firstFrame = new Promise<string | null>((resolve) => {
    const started = Date.now();
    const tick = () => {
      const f = grabFrame(true);
      if (f) return resolve(f);
      if (Date.now() - started > FIRST_FRAME_WAIT_MS) return resolve(null);
      setTimeout(tick, 100);
    };
    tick();
  });

  // ---- Realtime agent ----------------------------------------------------------------------------
  const transcript: TranscriptSegment[] = [];
  // Summed provider usage (tokens by modality), so real cost per session can be measured.
  const usage: Record<string, unknown> = { responses: 0 };
  let endPromise: Promise<void> | null = null;

  const endPath = `/sessions/${sessionId}/end`;
  const endBody = () => ({ transcript, context: opts.getContext(), usage });

  // The tab is closing before /end got through (before Done, or while saving): tell the server anyway, so the
  // report still becomes a ticket. The body must fit a keepalive request: drop the full logs, then keep only the
  // newest entries of everything else, fewer each round, until it does.
  const onPageHide = () => {
    const body = endBody();
    let json = JSON.stringify(body);
    for (
      let n = 256;
      bytes(json) > MAX_UNLOAD_BYTES && n >= 0;
      n = n ? n >> 1 : -1
    ) {
      const newest = <T>(list: T[]) => list.slice(Math.max(0, list.length - n));
      const c = body.context;
      json = JSON.stringify({
        ...body,
        transcript: newest(body.transcript),
        context: {
          consoleLogs: [],
          networkRequests: [],
          consoleErrors: newest(c.consoleErrors),
          failedRequests: newest(c.failedRequests),
          clicks: newest(c.clicks),
          navigations: newest(c.navigations),
        },
      });
    }
    void api(endPath, json, { keepalive: true }).catch(() => {});
  };
  // Before the agent's handshake, the first wait since /sessions: a tab closed while it connects still ends.
  addEventListener("pagehide", onPageHide);

  const exchange = relayExchange({
    apiBase,
    publicKey,
    connectUrl: created.realtime.connectUrl,
    timeoutMs: REQUEST_TIMEOUT_MS,
    markOwn: opts.markOwn,
  });

  let agent: RealtimeClient | null = null;
  try {
    agent = await CONNECTORS[created.realtime.provider](
      created.realtime,
      mic,
      {
        onTranscript: (s) => {
          // A spoken card number is cut from the transcript before it is shown, stored or sent.
          // `at` is when the speech started, so a late transcript still sits where it was said.
          const seg = {
            role: s.role,
            text: redactCardNumbers(s.text),
            at: Math.max(0, (s.startedAt ?? Date.now()) - startedAt),
          };
          insertByStart(transcript, seg);
          opts.onTranscript(seg);
        },
        onEndRequested: () => void end("agent"),
        onRemoteStream: (stream) =>
          audioCtx.createMediaStreamSource(stream).connect(mixDest),
        onUsage: (u) => {
          addNumbers(usage, u);
          usage.responses = (usage.responses as number) + 1;
        },
      },
      firstFrame,
      exchange,
    );
  } catch {
    // Without the agent the recording is still useful: keep going.
  }

  const frameTimer = setInterval(() => {
    if (!agent) return;
    const frame = grabFrame(false);
    if (frame) agent.sendFrame(frame);
  }, FRAME_CHECK_MS);

  // ---- Lifecycle ---------------------------------------------------------------------------------
  const capTimer = setTimeout(
    () => void end("timeout"),
    created.maxSessionSeconds * 1000,
  );
  requestStop = () => void end("share-stopped");

  function end(reason: Parameters<SessionHandle["end"]>[0]): Promise<void> {
    if (endPromise) return endPromise;
    endPromise = (async () => {
      onStatus("uploading");
      clearTimeout(capTimer);
      clearInterval(frameTimer);
      clearInterval(eventTimer);
      stopNav?.();
      stopDiagnostics?.();
      stopRrweb?.();
      agent?.close();

      // Stop capture immediately (privacy: indicators off), then drain remaining uploads.
      if (recorder.state !== "inactive") {
        const stopped = new Promise<void>((r) =>
          recorder.addEventListener("stop", () => r(), { once: true }),
        );
        recorder.stop();
        await stopped;
      }
      for (const t of [...screen.getTracks(), ...mic.getTracks()]) t.stop();
      void audioCtx.close();
      masked.stop();

      await Promise.race([
        flushEvents().then(() => uploadChain),
        sleep(DRAIN_MS),
      ]);
      // Still queued after the drain (a slow uplink): the end of the recording will not arrive.
      const cutShort = unsentChunks > 0;
      endSent = true;
      // /end is safe to repeat, so a dropped connection gets a few more tries.
      for (let attempt = 0; ; attempt++) {
        try {
          await api(endPath, endBody());
          removeEventListener("pagehide", onPageHide);
          const notes = [
            reason === "timeout" && "The session time limit was reached.",
            (uploadFailures || cutShort) &&
              "Part of the recording could not be uploaded.",
          ]
            .filter(Boolean)
            .join(" ");
          onStatus("done", notes || undefined);
          return;
        } catch {
          if (attempt === 2) {
            removeEventListener("pagehide", onPageHide);
            return onStatus("error", "We couldn't send your report.");
          }
          await sleep(1000 * 2 ** attempt);
        }
      }
    })();
    return endPromise;
  }

  if (stopRequested) void end("share-stopped");
  else onStatus("listening");
  return { end };
}
