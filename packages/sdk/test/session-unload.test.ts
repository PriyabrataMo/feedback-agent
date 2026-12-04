import { afterEach, beforeEach, expect, mock, test } from "bun:test";
import type { PageContext, SessionHandle } from "../src/types";

// runSession with the browser faked out: no media, no rrweb, no canvas. Only the requests it makes are real.
mock.module("rrweb", () => ({
  EventType: { Meta: 4 },
  record: Object.assign(() => () => {}, { addCustomEvent() {} }),
}));
// bun shares module mocks across test files: keep the real exports, replace only what needs a browser.
const realMask = await import("../src/mask-video");
mock.module("../src/mask-video", () => ({
  ...realMask,
  maskVideo: () => ({
    stream: new MediaStream([]),
    canvas: {},
    ready: () => false,
    stop() {},
  }),
}));
mock.module("../src/realtime/mock", () => ({
  connectMock: async () => ({ sendFrame() {}, close() {} }),
}));

const { runSession } = await import("../src/session");

const track = (kind: string) =>
  Object.assign(new EventTarget(), { kind, stop() {} });

class FakeStream {
  constructor(private tracks: { kind: string; stop(): void }[] = []) {}
  getTracks = () => this.tracks;
  getVideoTracks = () => this.tracks.filter((t) => t.kind === "video");
  getAudioTracks = () => this.tracks.filter((t) => t.kind === "audio");
}

class FakeRecorder extends EventTarget {
  static isTypeSupported = () => true;
  mimeType = "video/webm";
  state = "inactive";
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  start() {
    this.state = "recording";
  }
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: new Blob(["chunk"]) });
    this.dispatchEvent(new Event("stop"));
  }
}

type Sent = { url: string; init: RequestInit };
let sent: Sent[];
let uplinkWorks = false;
let page = new EventTarget();
const saved: Record<string, unknown> = {};
const fakes: Record<string, unknown> = {
  MediaStream: FakeStream,
  MediaRecorder: FakeRecorder,
  AudioContext: class {
    createMediaStreamDestination = () => ({ stream: new FakeStream() });
    createMediaStreamSource = () => ({ connect() {} });
    close = async () => {};
  },
  document: { createElement: () => ({ getContext: () => null }) },
  location: { href: "https://shop.example/cart" },
  innerWidth: 1280,
  innerHeight: 800,
  addEventListener: (...a: Parameters<EventTarget["addEventListener"]>) =>
    page.addEventListener(...a),
  removeEventListener: (...a: Parameters<EventTarget["removeEventListener"]>) =>
    page.removeEventListener(...a),
};

beforeEach(() => {
  for (const [name, value] of Object.entries(fakes)) {
    saved[name] = (globalThis as Record<string, unknown>)[name];
    (globalThis as Record<string, unknown>)[name] = value;
  }
  sent = [];
  uplinkWorks = false;
  page = new EventTarget(); // a new page each test: an earlier session's listeners stay on the old one
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    sent.push({ url, init });
    if (init.method === "PUT")
      return uplinkWorks
        ? new Response(null, { status: 200 })
        : new Promise<Response>(() => {}); // a slow uplink: never finishes
    if (url.endsWith("/sessions"))
      return Response.json({
        sessionId: "ses_1",
        maxSessionSeconds: 180,
        realtime: { provider: "mock", connectUrl: "/x" },
      });
    if (url.endsWith("/upload-url"))
      return Response.json({ url: "https://bucket.example/put" });
    return Response.json({ ok: true });
  }) as unknown as typeof fetch;
});

afterEach(() => {
  Object.assign(globalThis, saved);
});

const emptyContext = (): PageContext => ({
  consoleLogs: [],
  networkRequests: [],
  consoleErrors: [],
  failedRequests: [],
  clicks: [],
  navigations: [],
});

async function start(getContext = emptyContext): Promise<SessionHandle> {
  return runSession({
    apiBase: "https://api.example",
    publicKey: "pk_test",
    user: null,
    screen: new FakeStream([track("video")]) as never,
    mic: new FakeStream([track("audio")]) as never,
    getContext,
    onStatus: () => {},
    onTranscript: () => {},
  });
}

const ends = () => sent.filter((s) => s.url.endsWith("/sessions/ses_1/end"));
const tick = () => new Promise((r) => setTimeout(r, 0));

test("closing the tab while the report is still saving still ends the session", async () => {
  const session = await start();
  void session.end("user"); // the last chunk is still uploading: "Saving your report…"
  await tick();
  expect(ends()).toHaveLength(0);

  page.dispatchEvent(new Event("pagehide"));
  expect(ends()).toHaveLength(1);
  expect(ends()[0].init.keepalive).toBe(true);
});

test("once the report is sent, closing the tab sends nothing more", async () => {
  uplinkWorks = true;
  const session = await start();
  await session.end("user");
  expect(ends()).toHaveLength(1);
  page.dispatchEvent(new Event("pagehide"));
  expect(ends()).toHaveLength(1);
});

test("the /end sent as the tab closes fits the browser's keepalive limit on an error-heavy page", async () => {
  const entry = (n: number) => ({
    level: "error",
    message: `TypeError ${n}: ${"x".repeat(1000)}`,
    at: n,
  });
  const request = (n: number) => ({
    method: "GET",
    url: `https://shop.example/api/${"y".repeat(500)}/${n}`,
    status: 500,
    at: n,
  });
  const heavy = (): PageContext =>
    ({
      ...emptyContext(),
      consoleLogs: Array.from({ length: 50 }, (_, n) => entry(n)),
      consoleErrors: Array.from({ length: 50 }, (_, n) => entry(n)),
      networkRequests: Array.from({ length: 50 }, (_, n) => request(n)),
      failedRequests: Array.from({ length: 50 }, (_, n) => request(n)),
    }) as unknown as PageContext;
  await start(heavy);

  page.dispatchEvent(new Event("pagehide"));
  const [end] = ends();
  const body = end.init.body as string;
  expect(new TextEncoder().encode(body).length).toBeLessThanOrEqual(60_000);
  const context = JSON.parse(body).context as PageContext;
  // What is kept is the newest: the errors just before the tab closed.
  expect(context.consoleErrors.at(-1)?.message).toStartWith("TypeError 49:");
});

test("when the last of the recording is still uploading at /end, the end user is told part of it was lost", async () => {
  const realSetTimeout = globalThis.setTimeout;
  // Only the 30 s upload drain passes at once; every other wait keeps its length.
  globalThis.setTimeout = ((fn: () => void, ms?: number) =>
    realSetTimeout(fn, ms === 30_000 ? 0 : ms)) as typeof setTimeout;
  const statuses: [string, string | undefined][] = [];
  try {
    const session = await runSession({
      apiBase: "https://api.example",
      publicKey: "pk_test",
      user: null,
      screen: new FakeStream([track("video")]) as never,
      mic: new FakeStream([track("audio")]) as never,
      getContext: emptyContext,
      onStatus: (status, detail) => statuses.push([status, detail]),
      onTranscript: () => {},
    });
    await session.end("user");
  } finally {
    globalThis.setTimeout = realSetTimeout;
  }
  expect(statuses.at(-1)).toEqual([
    "done",
    "Part of the recording could not be uploaded.",
  ]);
});

/** Retries and back-off pass at once. The 30 s upload drain keeps its length: the uploads must finish on their own. */
async function withFastTimers<T>(work: () => Promise<T>): Promise<T> {
  const realSetTimeout = globalThis.setTimeout;
  globalThis.setTimeout = ((fn: () => void, ms?: number) =>
    realSetTimeout(fn, (ms ?? 0) < 30_000 ? 0 : ms)) as typeof setTimeout;
  try {
    return await work();
  } finally {
    globalThis.setTimeout = realSetTimeout;
  }
}

test("a chunk recorded while the network is down is uploaded once it is back, not dropped", async () => {
  uplinkWorks = true;
  const realFetch = globalThis.fetch;
  let down = 6; // more failed tries than the old loop allowed: about ten seconds without a connection
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    if (url.endsWith("/upload-url") && down-- > 0)
      throw new TypeError("Failed to fetch");
    return realFetch(url, init);
  }) as unknown as typeof fetch;
  const statuses: [string, string | undefined][] = [];
  const session = await runSession({
    apiBase: "https://api.example",
    publicKey: "pk_test",
    user: null,
    screen: new FakeStream([track("video")]) as never,
    mic: new FakeStream([track("audio")]) as never,
    getContext: emptyContext,
    onStatus: (status, detail) => statuses.push([status, detail]),
    onTranscript: () => {},
  });
  await withFastTimers(() => session.end("user"));
  expect(sent.filter((s) => s.init.method === "PUT")).toHaveLength(1);
  expect(statuses.at(-1)).toEqual(["done", undefined]);
});

test("an upload the API refuses for good is not tried again", async () => {
  const realFetch = globalThis.fetch;
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    if (url.endsWith("/upload-url")) {
      sent.push({ url, init });
      return Response.json({ error: "session_ended" }, { status: 409 });
    }
    return realFetch(url, init);
  }) as unknown as typeof fetch;
  const session = await start();
  await withFastTimers(() => session.end("user"));
  expect(sent.filter((s) => s.url.endsWith("/upload-url"))).toHaveLength(1);
});
