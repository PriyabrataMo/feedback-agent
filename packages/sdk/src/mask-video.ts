import {
  BLOCK_SELECTOR,
  MASK_TEXT_SELECTOR,
  WIDGET_CLASS,
  fieldPrivacy,
  hasCardNumber,
} from "./privacy";

const FPS = 15;
/** Captured frames lag the DOM by a few frames: cover where a region was over this window, not just now. */
const TRAIL_MS = 500;
const PAD = 6;
/** Cross-origin payment iframes (Stripe Elements, Braintree, Adyen...) can't be inspected, so cover them whole. */
const PAYMENT_FRAME = /stripe|braintree|adyen|checkout|paypal|square|recurly|chargebee|card|payment/i;

const MARKED = `${BLOCK_SELECTOR},${MASK_TEXT_SELECTOR}`;
const SELECTOR = `input,textarea,select,iframe,${MARKED}`;

type Rect = { x: number; y: number; w: number; h: number };

function isSensitive(el: Element): boolean {
  if (el.closest(`.${WIDGET_CLASS}`)) return false;
  if (el.matches(MARKED)) return true;
  const tag = el.tagName;
  if (tag === "IFRAME") {
    const f = el as HTMLIFrameElement;
    return PAYMENT_FRAME.test(`${f.src} ${f.name} ${f.title}`);
  }
  // input, textarea, select
  if (fieldPrivacy((n) => el.getAttribute(n)) === "secret") return true;
  return hasCardNumber((el as HTMLInputElement).value ?? "");
}

/**
 * The tab capture is real pixels, which can't be redacted after recording. So the raw track is only ever
 * drawn onto a canvas, sensitive regions are painted over with solid boxes (a blur can be reversed or read
 * through), and only the canvas stream reaches MediaRecorder and the agent. Fails closed: if the regions
 * can't be computed, the whole frame is covered.
 */
export function maskVideo(track: MediaStreamTrack) {
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.srcObject = new MediaStream([track]);
  void video.play().catch(() => {});
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d")!;

  // Text nodes showing a card number, kept up to date from DOM mutations instead of a full scan per frame.
  const cardText = new Set<Text>();
  const check = (t: Text) =>
    hasCardNumber(t.data) ? cardText.add(t) : cardText.delete(t);
  const scan = (root: Node) => {
    if (root.nodeType === Node.TEXT_NODE) return void check(root as Text);
    if (root.nodeType !== Node.ELEMENT_NODE) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) check(n as Text);
  };
  const observer = new MutationObserver((records) => {
    for (const r of records)
      r.type === "characterData" ? scan(r.target) : r.addedNodes.forEach(scan);
  });
  observer.observe(document.documentElement, {
    subtree: true,
    childList: true,
    characterData: true,
  });
  scan(document.documentElement);

  const currentRects = (): Rect[] => {
    const out: Rect[] = [];
    const add = (r: DOMRect) => {
      if (r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0)
        out.push({ x: r.left, y: r.top, w: r.width, h: r.height });
    };
    for (const el of document.querySelectorAll(SELECTOR))
      if (isSensitive(el)) add(el.getBoundingClientRect());
    const range = document.createRange();
    for (const t of cardText) {
      if (!t.isConnected) {
        cardText.delete(t);
        continue;
      }
      range.selectNodeContents(t);
      for (const r of range.getClientRects()) add(r);
    }
    return out;
  };

  let trail: { at: number; rects: Rect[] }[] = [];
  let drawn = false;
  const draw = () => {
    const { videoWidth: w, videoHeight: h } = video;
    if (!w || !h || video.readyState < 2) return;
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    ctx.drawImage(video, 0, 0, w, h);
    ctx.fillStyle = "#6b7280";
    try {
      const now = performance.now();
      trail = trail.filter((t) => now - t.at < TRAIL_MS);
      trail.push({ at: now, rects: currentRects() });
      // Layout px to video px; pinch zoom shows only the visual viewport.
      const vv = window.visualViewport;
      const zoom = vv?.scale ?? 1;
      const sx = (w * zoom) / innerWidth;
      const sy = (h * zoom) / innerHeight;
      const ox = vv?.offsetLeft ?? 0;
      const oy = vv?.offsetTop ?? 0;
      for (const { rects } of trail)
        for (const r of rects)
          ctx.fillRect(
            (r.x - ox - PAD) * sx,
            (r.y - oy - PAD) * sy,
            (r.w + PAD * 2) * sx,
            (r.h + PAD * 2) * sy,
          );
    } catch {
      ctx.fillRect(0, 0, w, h);
    }
    drawn = true;
  };
  const timer = setInterval(draw, 1000 / FPS);
  const stream = canvas.captureStream(FPS);

  return {
    /** The masked video: the only one to record or send. */
    stream,
    /** The masked frames, for the agent's screenshots. Empty until `ready()`. */
    canvas,
    ready: () => drawn,
    stop() {
      clearInterval(timer);
      observer.disconnect();
      for (const t of stream.getTracks()) t.stop();
      video.srcObject = null;
    },
  };
}
