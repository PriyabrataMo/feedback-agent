import { installContextCollector, subscribeDiagnostics } from "./context";
import { subscribeNavigation } from "./nav";
import { ownRequests } from "./own-requests";
import { WIDGET_CLASS } from "./privacy";
import { refusalMessage } from "./refusals";
import { elapsedLabel, mediaMessage, parseAccent, sideOf } from "./widget-text";
import type {
  EndUser,
  SessionHandle,
  SessionStatus,
  TranscriptSegment,
} from "./types";

/**
 * Tiny classic-script entry: <script src=".../sdk/loader.js" data-key="pk_..." data-api="https://api..."></script>
 * Renders the button, keeps passive page context, and only fetches the heavy session module
 * (rrweb, recorder, realtime) when someone clicks.
 */
const script = document.currentScript as HTMLScriptElement | null;
const publicKey = script?.dataset.key;
const scriptUrl = script?.src ? new URL(script.src) : null;

// Capabilities, not browser brands: without all of these a report cannot be recorded, so no button is shown.
const supported =
  isSecureContext &&
  !!navigator.mediaDevices?.getDisplayMedia &&
  !!navigator.mediaDevices?.getUserMedia &&
  "MediaRecorder" in window &&
  "RTCPeerConnection" in window;

if (!publicKey || !scriptUrl) {
  console.warn("[showbug] missing data-key on the script tag");
} else if (!supported) {
  (window as any).Showbug = { identify() {} };
  console.info(
    "[showbug] The report button is hidden: recording needs HTTPS (or localhost) and a desktop browser with screen capture.",
  );
} else {
  // The API lives on its own origin (FastAPI); data-api overrides the default of the script's own origin.
  const apiBase = script?.dataset.api?.replace(/\/$/, "") || scriptUrl.origin;
  // data-demo: the public demo page (showbugai.com/demo) hears how its visitor's report goes, as window events.
  const demo = script?.dataset.demo !== undefined;
  const tell = (detail: Record<string, unknown>) => {
    if (demo)
      window.dispatchEvent(new CustomEvent("showbug:demo", { detail }));
  };
  // data-mask-all-text on the script tag hides all page text, not just form fields (docs/privacy).
  const maskAttr = script?.dataset.maskAllText;
  const maskAllText = maskAttr !== undefined && maskAttr !== "false";
  // What is and is not hidden, said plainly; the docs have the full list.
  const hidden = maskAllText
    ? "Form fields and page text are covered in the video and hidden in the replay."
    : "Form fields are covered in the video and hidden in the replay, passwords and card fields always. Other page text is recorded as shown.";
  const sessionModuleUrl = new URL("session.js", scriptUrl).href;
  // The SDK's own traffic (API calls, chunk uploads, the agent handshake) stays out of the customer's diagnostics.
  const own = ownRequests(apiBase);
  const getContext = installContextCollector(own.isOwn);

  let user: EndUser | null = null;
  (window as any).Showbug = {
    identify(u: EndUser) {
      user = u;
    },
  };

  // Script options: data-label (the button's words), data-color (a hex accent), data-position (left or right).
  const label =
    (script?.dataset.label ?? "").trim().slice(0, 40) || "Report a problem";
  const accent = parseAccent(script?.dataset.color);
  const host = document.createElement("div");
  host.setAttribute("data-private", "");
  host.className = WIDGET_CLASS;
  host.style.cssText = `position:fixed;${sideOf(script?.dataset.position)}:20px;bottom:20px;z-index:2147483647;`;
  if (accent) {
    host.style.setProperty("--accent", accent.bg);
    host.style.setProperty("--on-accent", accent.fg);
  }
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `
    <style>
      :host { all: initial; --bg:#fff; --fg:#111; --muted:#4a4a52; --line:#d4d4da; --soft:#eceef2; --agent:#0a7a3d; --err:#b00020; --ring:rgba(0,0,0,.18); --accent:#111; --on-accent:#fff; }
      @media (prefers-color-scheme: dark) {
        :host { --bg:#1c1c1e; --fg:#f2f2f2; --muted:#b4b4bb; --line:#3a3a3c; --soft:#2c2c2e; --agent:#5fd39a; --err:#ff9a9a; --ring:rgba(255,255,255,.35); --accent:#f2f2f2; --on-accent:#111; }
      }
      * { box-sizing: border-box; font-family: system-ui, -apple-system, sans-serif; }
      button { cursor: pointer; border: 0; border-radius: 999px; font-size: 14px; min-height: 36px; }
      button:focus-visible, summary:focus-visible { outline: 2px solid #3b82f6; outline-offset: 2px; }
      button:disabled { opacity: .55; cursor: default; }
      .fab { background: var(--accent); color: var(--on-accent); padding: 12px 18px; box-shadow: 0 0 0 1px var(--ring), 0 4px 14px rgba(0,0,0,.28); }
      .panel:focus { outline: none; }
      .panel { width: 330px; max-width: calc(100vw - 40px); background: var(--bg); color: var(--fg); border: 1px solid var(--line); border-radius: 14px; padding: 16px; box-shadow: 0 8px 28px rgba(0,0,0,.25); }
      .panel h4 { margin: 0 0 6px; font-size: 16px; }
      .lead { font-size: 13px; line-height: 1.45; margin: 0 0 8px; }
      .what { margin: 0 0 12px; }
      .what summary { font-size: 12px; color: var(--muted); cursor: pointer; width: fit-content; border-radius: 4px; }
      .consent { font-size: 12px; color: var(--muted); margin: 6px 0 0; line-height: 1.45; }
      .row { display: flex; gap: 8px; flex-wrap: wrap; }
      .primary { background: var(--accent); color: var(--on-accent); padding: 9px 16px; }
      .ghost { background: var(--soft); color: var(--fg); padding: 9px 16px; }
      .status { font-size: 13px; color: var(--muted); margin-bottom: 4px; }
      .timer { font-size: 12px; font-variant-numeric: tabular-nums; color: var(--muted); margin-bottom: 8px; }
      .timer.warn { color: var(--err); font-weight: 600; }
      .log { max-height: 180px; overflow: auto; font-size: 13px; margin-bottom: 10px; }
      .log p { margin: 5px 0; line-height: 1.4; }
      .log b { font-size: 11px; text-transform: uppercase; letter-spacing: .04em; margin-right: 4px; }
      .log .agent { color: var(--agent); }
      .dot { display:inline-block; width:8px; height:8px; border-radius:50%; background:#e22; margin-right:6px; animation: pulse 1.2s infinite; }
      .error { font-size: 13px; color: var(--err); margin: 0 0 10px; }
      .error:empty { display: none; }
      .finish { text-align: center; padding: 6px 0 2px; }
      .tick { width: 44px; height: 44px; margin: 0 auto 10px; border-radius: 50%; background: var(--agent); color: var(--bg); display: grid; place-items: center; font-size: 24px; line-height: 1; }
      .finish p { margin: 0 0 4px; font-size: 15px; font-weight: 600; }
      .finish .note { font-size: 12px; font-weight: 400; color: var(--muted); }
      .finish .row { justify-content: center; margin-top: 12px; }
      @keyframes pulse { 50% { opacity: .3; } }
      @media (prefers-reduced-motion: reduce) { .dot { animation: none; } }
      [hidden] { display: none !important; }
    </style>
    <button class="fab" part="fab"></button>
    <div class="panel" role="dialog" aria-label="Report a problem" aria-modal="true" tabindex="-1" hidden>
      <div class="intro">
        <h4>Show us what went wrong</h4>
        <p class="lead">We'll record this tab and your voice while an assistant asks a few questions. Passwords and card numbers are hidden.</p>
        <details class="what">
          <summary>What is recorded?</summary>
          <p class="consent">You'll be asked to share this tab and your microphone. A voice assistant (powered by an AI provider) will ask a few questions. We record the tab video, your voice, a replay of the page, and recent console and network activity (no request bodies, headers or URL query values). ${hidden} Everything you say is kept, so please don't read out passwords or card numbers.</p>
        </details>
        <p class="error" role="alert"></p>
        <div class="row"><button class="primary start">Start recording</button><button class="ghost cancel">Not now</button></div>
      </div>
      <div class="live" hidden>
        <div class="status" aria-live="polite"></div>
        <div class="timer" role="timer" hidden></div>
        <div class="log"></div>
        <div class="row"><button class="primary done">Done</button><button class="ghost mute" aria-pressed="false" hidden>Mute</button></div>
      </div>
      <div class="finish" role="status" hidden>
        <div class="tick" aria-hidden="true">✓</div>
        <p>Thanks, your report was sent</p>
        <p class="note"></p>
        <div class="row"><button class="primary close">Close</button></div>
      </div>
    </div>`;
  document.documentElement.append(host);

  const $ = <T extends Element>(sel: string) => root.querySelector<T>(sel)!;
  const fab = $<HTMLButtonElement>(".fab");
  const panel = $<HTMLDivElement>(".panel");
  const intro = $<HTMLDivElement>(".intro");
  const live = $<HTMLDivElement>(".live");
  const statusEl = $<HTMLDivElement>(".status");
  const log = $<HTMLDivElement>(".log");
  const doneBtn = $<HTMLButtonElement>(".done");
  const startBtn = $<HTMLButtonElement>(".start");
  const errorEl = $<HTMLParagraphElement>(".error");
  const timerEl = $<HTMLDivElement>(".timer");
  const muteBtn = $<HTMLButtonElement>(".mute");
  const finish = $<HTMLDivElement>(".finish");
  const finishNote = $<HTMLParagraphElement>(".finish .note");
  fab.textContent = label;

  let micStream: MediaStream | null = null;
  let muted = false;
  let limit: number | undefined; // seconds a report may run, from the API
  let startedAt = 0;
  let clockTimer: ReturnType<typeof setInterval> | undefined;
  let connectTimer: ReturnType<typeof setTimeout> | undefined;
  let finishTimer: ReturnType<typeof setTimeout> | undefined;
  const tick = () => {
    const elapsed = (Date.now() - startedAt) / 1000;
    timerEl.textContent = elapsedLabel(elapsed, limit);
    timerEl.classList.toggle("warn", !!limit && limit - elapsed <= 30);
  };
  const stopTimers = () => {
    clearInterval(clockTimer);
    clearTimeout(connectTimer);
    clearTimeout(finishTimer);
    clockTimer = undefined;
  };

  const reset = () => {
    stopTimers();
    panel.hidden = true;
    fab.hidden = false;
    intro.hidden = false;
    live.hidden = true;
    finish.hidden = true;
    log.textContent = "";
    errorEl.textContent = "";
    doneBtn.disabled = false;
    startBtn.disabled = false;
    timerEl.hidden = true;
    muteBtn.hidden = true;
    muted = false;
    micStream = null;
    limit = undefined;
    muteBtn.textContent = "Mute";
    muteBtn.setAttribute("aria-pressed", "false");
    panel.setAttribute("aria-modal", "true");
  };
  /** Whether the keyboard is in the widget (the host holds the focus of anything in its shadow root). */
  const focusInside = () => document.activeElement === host;
  /** Closes by itself (the sent screen, an error): the focus goes back to the button if it was in the panel. */
  const settle = () => {
    const had = focusInside();
    reset();
    if (had) fab.focus();
  };
  /** Back to the intro with a reason, instead of the panel closing without a word. */
  const refuse = (message: string) => {
    reset();
    fab.hidden = true;
    panel.hidden = false;
    errorEl.textContent = message;
    startBtn.focus(); // it was disabled while asking, which dropped the focus
  };

  const LABELS: Record<SessionStatus, string> = {
    connecting: "Connecting…",
    listening: '<span class="dot"></span>Recording. Describe the problem.',
    "wrapping-up": "Wrapping up…",
    uploading: "Saving your report…",
    done: "Thanks, your report was sent.",
    error: "Something went wrong.",
  };

  // Each line says who spoke, in words (colour alone would not tell the two apart).
  const addLine = (s: TranscriptSegment) => {
    const p = document.createElement("p");
    p.className = s.role;
    const who = document.createElement("b");
    who.textContent = s.role === "agent" ? "Assistant" : "You";
    p.append(who, document.createTextNode(` ${s.text}`));
    log.append(p);
    log.scrollTop = log.scrollHeight;
  };

  fab.addEventListener("click", () => {
    fab.hidden = true;
    panel.hidden = false;
    startBtn.focus();
  });
  const close = () => {
    reset();
    fab.focus();
  };
  $(".cancel").addEventListener("click", close);
  $(".close").addEventListener("click", close);
  muteBtn.addEventListener("click", () => {
    muted = !muted;
    micStream?.getAudioTracks().forEach((t) => (t.enabled = !muted));
    muteBtn.textContent = muted ? "Unmute" : "Mute";
    muteBtn.setAttribute("aria-pressed", String(muted));
  });

  /** What Tab can reach in the panel as it is now. */
  const stops = () =>
    [...panel.querySelectorAll<HTMLElement>("button, summary")].filter(
      (el) => !el.closest("[hidden]") && !(el as HTMLButtonElement).disabled,
    );
  // A modal dialog, except while recording: the visitor then shows the problem on the page itself, so the
  // keyboard may leave the panel, and Escape brings it back to Done. There is no way to throw a recording
  // away (the API keeps what was sent), so Done is the one way to stop.
  document.addEventListener("keydown", (e) => {
    if (panel.hidden || e.defaultPrevented) return;
    const recording = !live.hidden;
    if (e.key === "Escape") {
      if (!recording) close();
      else if (!doneBtn.disabled) doneBtn.focus();
      return;
    }
    if (e.key !== "Tab" || recording) return;
    const items = stops();
    if (items.length === 0) return;
    const first = items[0]!;
    const last = items[items.length - 1]!;
    const current = focusInside() ? root.activeElement : null;
    const outside = !current || current === panel;
    if (outside || current === (e.shiftKey ? first : last)) {
      e.preventDefault();
      (e.shiftKey ? last : first).focus();
    }
  });

  startBtn.addEventListener("click", async () => {
    startBtn.disabled = true; // a second click during the permission prompts would open a second session
    // getDisplayMedia needs the click's transient user activation, so it must be the first await.
    let screen: MediaStream;
    let mic: MediaStream;
    try {
      screen = await navigator.mediaDevices.getDisplayMedia({
        video: { displaySurface: "browser" },
        audio: false,
        preferCurrentTab: true,
      } as DisplayMediaStreamOptions);
    } catch (err) {
      refuse(mediaMessage("screen", (err as { name?: string })?.name));
      return;
    }
    try {
      mic = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      });
    } catch (err) {
      // The screen was granted: don't leave "Sharing this tab" running because the microphone was refused.
      screen.getTracks().forEach((t) => t.stop());
      refuse(mediaMessage("mic", (err as { name?: string })?.name));
      return;
    }
    micStream = mic;
    // Hints only: a window/whole-screen share can't be covered by our DOM masking, so require a tab.
    if (
      screen.getVideoTracks()[0]?.getSettings().displaySurface !== undefined &&
      screen.getVideoTracks()[0].getSettings().displaySurface !== "browser"
    ) {
      [...screen.getTracks(), ...mic.getTracks()].forEach((t) => t.stop());
      refuse("Share this browser tab, not a window or your whole screen.");
      return;
    }

    intro.hidden = true;
    live.hidden = false;
    panel.setAttribute("aria-modal", "false");
    doneBtn.disabled = true; // until the session listens
    panel.focus(); // Start is gone; Done takes the focus once it can be pressed
    let handle: SessionHandle | null = null;
    let ending = false;
    // Set now, not once the session module answers: Done is pressable from the first "listening".
    doneBtn.onclick = () => {
      ending = true;
      void handle?.end("user");
    };
    const setStatus = (status: SessionStatus, detail?: string) => {
      clearTimeout(connectTimer);
      if (status === "connecting" && !detail)
        connectTimer = setTimeout(
          () =>
            setStatus(
              "connecting",
              "Still connecting. This can take a few seconds.",
            ),
          5000,
        );
      if (status === "listening" && !clockTimer) {
        startedAt = Date.now();
        tick();
        clockTimer = setInterval(tick, 1000);
      } else if (status !== "listening") {
        clearInterval(clockTimer);
        clockTimer = undefined;
      }
      timerEl.hidden = status !== "listening";
      muteBtn.hidden = status !== "listening";
      statusEl.innerHTML = LABELS[status] + (detail ? ` <em></em>` : "");
      if (detail) statusEl.querySelector("em")!.textContent = detail;
      const wasDisabled = doneBtn.disabled;
      const hadDone = root.activeElement === doneBtn;
      doneBtn.disabled = status !== "listening" && status !== "wrapping-up";
      if (wasDisabled && !doneBtn.disabled && root.activeElement === panel)
        doneBtn.focus();
      else if (hadDone && doneBtn.disabled) panel.focus();
      if (status === "done" || status === "error") tell({ type: status });
      if (status === "done") {
        // The panel gives way to a plain "sent" screen, which stays long enough to be read.
        live.hidden = true;
        finishNote.textContent = detail ?? "";
        finish.hidden = false;
        panel.setAttribute("aria-modal", "true");
        $<HTMLButtonElement>(".close").focus();
        finishTimer = setTimeout(settle, 6000);
      }
      if (status === "error") finishTimer = setTimeout(settle, 6000);
    };

    try {
      const mod: typeof import("./session") = await import(
        /* webpackIgnore: true */ sessionModuleUrl
      );
      handle = await mod.runSession({
        apiBase,
        publicKey,
        user,
        screen,
        mic,
        getContext,
        maskAllText,
        release: script?.dataset.release,
        environment: script?.dataset.environment,
        subscribeNavigation,
        subscribeDiagnostics,
        markOwn: own.markOwn,
        onStatus: setStatus,
        onTranscript: addLine,
        onStarted: ({ maxSeconds, sessionId, viewToken }) => {
          limit = maxSeconds;
          if (viewToken) tell({ type: "started", sessionId, viewToken });
        },
        challenge: () => script?.dataset.challenge || undefined,
      });
    } catch (err) {
      for (const t of [...screen.getTracks(), ...mic.getTracks()]) t.stop();
      const { status, code } = (err ?? {}) as {
        status?: number;
        code?: string;
      };
      // Back to the first screen with the reason and the button to try again, not a panel that vanishes.
      refuse(refusalMessage(status, code));
      tell({ type: "refused", status, code });
      return;
    }
    if (ending) void handle.end("user");
  });
}
