import {
  BLOCK_SELECTOR,
  MASK_TEXT_SELECTOR,
  WIDGET_CLASS,
  coveredInVideo,
  hasCardNumber,
} from "./privacy";

const FPS = 15;
/** Captured frames lag the DOM by a few frames: cover where a region was over this window, not just now. */
const TRAIL_MS = 500;
const PAD = 6;
/**
 * Shadow roots, frames and text are looked up again when the page changed (at most every REDISCOVER_MIN_MS,
 * or ten times the last lookup's cost on a huge page) and regardless every REDISCOVER_MS.
 */
const REDISCOVER_MIN_MS = 250;
const REDISCOVER_MS = 500;
/** With maskAllText, past this many text boxes the frame is covered whole instead of costing a rect read each. */
const MAX_TEXT_BOXES = 3000;

const MARKED = `${BLOCK_SELECTOR},${MASK_TEXT_SELECTOR}`;
const SELECTOR = `input,textarea,select,iframe,frame,${MARKED}`;
const FRAMES = new Set(["IFRAME", "FRAME"]);

type Rect = { x: number; y: number; w: number; h: number };

/** A frame's document, or null when it is cross-origin or sandboxed: nothing inside it can be inspected. */
function frameDoc(el: Element): Document | null {
  try {
    return (el as HTMLIFrameElement).contentDocument;
  } catch {
    return null;
  }
}

/**
 * Whether an element's box is painted over. Every text-like field and editor is (data-showbug-unmask opts
 * out), and so is a frame we cannot look into, which fails closed. A frame we can read is walked instead,
 * unless it is an editing surface (designMode).
 */
export function isCovered(el: Element): boolean {
  if (el.closest(`.${WIDGET_CLASS}`)) return false;
  if (el.matches(MARKED)) return true;
  const attr = (n: string) => el.getAttribute(n);
  if (FRAMES.has(el.tagName)) {
    const doc = frameDoc(el);
    return (
      attr("data-showbug-unmask") == null && (!doc || doc.designMode === "on")
    );
  }
  // An unmasked field still loses a card number typed into it.
  return (
    coveredInVideo(el.tagName.toLowerCase(), attr) ||
    hasCardNumber((el as HTMLInputElement).value ?? "")
  );
}

/**
 * The tab capture is real pixels, which can't be redacted after recording. So the raw track is only ever
 * drawn onto a canvas, sensitive regions are painted over with solid boxes (a blur can be reversed or read
 * through), and only the canvas stream reaches MediaRecorder and the agent. Fails closed: if the regions
 * can't be computed, the whole frame is covered.
 *
 * Regions are found in the page, its open shadow roots and its same-origin frames (a scaled or rotated
 * frame is covered whole). Closed shadow roots cannot be seen into. With `maskAllText` the box of every
 * element that holds text is covered too.
 */
export function maskVideo(
  track: MediaStreamTrack,
  { maskAllText = false } = {},
) {
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.srcObject = new MediaStream([track]);
  void video.play().catch(() => {});
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d")!;

  // Text nodes showing a card number (exact line boxes), and with maskAllText the element holding each
  // piece of text. Kept up to date from DOM mutations instead of a full scan per frame, and rebuilt from
  // scratch on every lookup so entries for text that is gone do not pile up.
  const cardText = new Set<Text>();
  const textBoxes = new Set<Element>();
  const check = (t: Text) => {
    hasCardNumber(t.data) ? cardText.add(t) : cardText.delete(t);
    if (maskAllText && t.parentElement && /\S/.test(t.data))
      textBoxes.add(t.parentElement);
  };
  const scan = (root: Node) => {
    if (root.nodeType === Node.TEXT_NODE) return void check(root as Text);
    if (!root.firstChild) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) check(n as Text);
  };

  let dirty = false;
  const observer = new MutationObserver((records) => {
    for (const r of records) {
      if (r.type === "characterData") scan(r.target);
      else if (r.addedNodes.length) {
        dirty = true;
        r.addedNodes.forEach(scan);
      }
    }
  });
  const WATCH = { subtree: true, childList: true, characterData: true };

  // Every document and shadow root to search, and the readable frames among them (parents first).
  let roots: (Document | ShadowRoot)[] = [];
  let frames: Element[] = [];
  const watched = new WeakSet<Node>();
  const discover = () => {
    roots = [];
    frames = [];
    cardText.clear();
    textBoxes.clear();
    const visit = (root: Document | ShadowRoot) => {
      roots.push(root);
      if (!watched.has(root)) {
        watched.add(root);
        observer.observe(root, WATCH);
      }
      scan(root);
      for (const el of root.querySelectorAll("*")) {
        if (el.shadowRoot) visit(el.shadowRoot);
        else if (FRAMES.has(el.tagName)) {
          const doc = frameDoc(el);
          if (!doc) continue;
          if (!watched.has(el)) {
            watched.add(el);
            el.addEventListener("load", () => (dirty = true));
          }
          frames.push(el);
          visit(doc);
        }
      }
    };
    visit(document);
  };
  discover();
  let lastLookup = performance.now();
  let minGap = REDISCOVER_MIN_MS;

  const currentRects = (): Rect[] => {
    const out: Rect[] = [];
    // Where each document's top-left sits in the page's viewport: a frame's rects are relative to it.
    const origin = new Map<Document, [number, number]>([[document, [0, 0]]]);
    const add = (r: DOMRect, doc: Document) => {
      const o = origin.get(doc);
      if (!o || r.width <= 0 || r.height <= 0) return;
      const x = r.left + o[0];
      const y = r.top + o[1];
      if (x + r.width > 0 && y + r.height > 0)
        out.push({ x, y, w: r.width, h: r.height });
    };
    for (const f of frames) {
      const base = origin.get(f.ownerDocument);
      const doc = frameDoc(f);
      if (!base || !doc) continue;
      const r = f.getBoundingClientRect();
      const { offsetWidth, offsetHeight } = f as HTMLElement;
      // A scaled or rotated frame breaks the offset maths: cover it whole rather than guess where things are.
      if (
        Math.abs(r.width - offsetWidth) > 1 ||
        Math.abs(r.height - offsetHeight) > 1
      ) {
        add(r, f.ownerDocument);
        continue;
      }
      origin.set(doc, [
        base[0] + r.left + f.clientLeft,
        base[1] + r.top + f.clientTop,
      ]);
    }
    for (const root of roots)
      for (const el of root.querySelectorAll(SELECTOR))
        if (isCovered(el)) add(el.getBoundingClientRect(), el.ownerDocument);
    if (textBoxes.size > MAX_TEXT_BOXES) throw new Error("too much text");
    for (const el of textBoxes) {
      if (el.isConnected) add(el.getBoundingClientRect(), el.ownerDocument);
      else textBoxes.delete(el);
    }
    for (const t of cardText) {
      if (!t.isConnected) {
        cardText.delete(t);
        continue;
      }
      const range = t.ownerDocument.createRange();
      range.selectNodeContents(t);
      for (const r of range.getClientRects()) add(r, t.ownerDocument);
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
      if (
        (dirty && now - lastLookup > minGap) ||
        now - lastLookup > REDISCOVER_MS
      ) {
        dirty = false;
        discover();
        lastLookup = performance.now();
        minGap = Math.max(REDISCOVER_MIN_MS, (lastLookup - now) * 10);
      }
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
