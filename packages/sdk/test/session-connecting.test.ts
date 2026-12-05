import { afterEach, beforeEach, expect, mock, test } from "bun:test";
import type { PageContext, SessionHandle, SessionStatus } from "../src/types";

// runSession with the browser faked out: no media, no rrweb, no canvas. Only the requests it makes are real,
// and the agent's handshake waits on `handshake`, so a test can act while the widget is still connecting.
// The gate is on the OpenAI connector, which no other test file replaces: bun shares module mocks across
// files, and another file's mock of the mock connector would otherwise win.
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
let handshake: Promise<void> = Promise.resolve();
const realOpenAI = await import("../src/realtime/openai");
mock.module("../src/realtime/openai", () => ({
  ...realOpenAI,
  connectOpenAI: async () => {
    await handshake;
    return { sendFrame() {}, close() {} };
  },
}));

// Its own copy of session.ts: the module keeps the connectors it saw when first loaded, and another test file may
// load it first, with its own mocks.
const { runSession } = await import("../src/session?connecting");

const track = (kind: string) =>
  Object.assign(new EventTarget(), {
    kind,
    readyState: "live",
    stop() {},
  });
type Track = ReturnType<typeof track>;
const finish = (t: Track) => {
  t.readyState = "ended";
  t.dispatchEvent(new Event("ended"));
};

class FakeStream {
  constructor(private tracks: Track[] = []) {}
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

let sent: { url: string; init: RequestInit }[];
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

let screen: Track;
let mic: Track;
let statuses: SessionStatus[];
let openHandshake: () => void;

beforeEach(() => {
  for (const [name, value] of Object.entries(fakes)) {
    saved[name] = (globalThis as Record<string, unknown>)[name];
    (globalThis as Record<string, unknown>)[name] = value;
  }
  sent = [];
  statuses = [];
  page = new EventTarget(); // a new page each test: an earlier session's listeners stay on the old one
  screen = track("video");
  mic = track("audio");
  handshake = new Promise((r) => (openHandshake = r));
  globalThis.fetch = (async (url: string, init: RequestInit) => {
    sent.push({ url, init });
    if (url.endsWith("/sessions"))
      return Response.json({
        sessionId: "ses_1",
        maxSessionSeconds: 180,
        realtime: { provider: "openai", connectUrl: "/x" },
      });
    if (url.endsWith("/upload-url"))
      return Response.json({ url: "https://bucket.example/put" });
    return Response.json({ ok: true });
  }) as unknown as typeof fetch;
});

afterEach(() => {
  openHandshake();
  Object.assign(globalThis, saved);
});

const context = (): PageContext => ({
  consoleLogs: [],
  networkRequests: [],
  consoleErrors: [],
  failedRequests: [],
  clicks: [],
  navigations: [],
});

const start = (): Promise<SessionHandle> =>
  runSession({
    apiBase: "https://api.example",
    publicKey: "pk_test",
    user: null,
    screen: new FakeStream([screen]) as never,
    mic: new FakeStream([mic]) as never,
    getContext: context,
    onStatus: (status) => statuses.push(status),
    onTranscript: () => {},
  });

const ends = () => sent.filter((s) => s.url.endsWith("/sessions/ses_1/end"));
const until = async (done: () => boolean) => {
  for (let i = 0; i < 200 && !done(); i++)
    await new Promise((r) => setTimeout(r, 5));
  expect(done()).toBe(true);
};
/** Started, and /sessions answered: the widget now waits on the agent's handshake. */
const connecting = async () => {
  const session = start();
  await until(() => sent.some((s) => s.url.endsWith("/sessions")));
  await new Promise((r) => setTimeout(r, 5));
  return { session }; // wrapped: an async function returning the promise would wait for it
};

test("Stop sharing while the assistant is still connecting ends the session", async () => {
  const { session } = await connecting();
  finish(screen);
  openHandshake();
  await session;

  await until(() => statuses.at(-1) === "done");
  expect(ends()).toHaveLength(1);
  expect(statuses).not.toContain("listening"); // never told to describe the problem to a session that is over
});

test("losing the mic while the assistant is still connecting ends the session", async () => {
  const { session } = await connecting();
  finish(mic);
  openHandshake();
  await session;

  await until(() => statuses.at(-1) === "done");
  expect(ends()).toHaveLength(1);
});

test("a screen share that stopped while the session was being created ends it", async () => {
  screen.readyState = "ended"; // over before /sessions answered: no event will come any more
  openHandshake();
  await start();

  await until(() => statuses.at(-1) === "done");
  expect(ends()).toHaveLength(1);
});

test("closing the tab while the assistant is still connecting still ends the session", async () => {
  await connecting();
  page.dispatchEvent(new Event("pagehide"));

  expect(ends()).toHaveLength(1);
  expect(ends()[0].init.keepalive).toBe(true);
});

test("a session that connects with its tracks live keeps recording", async () => {
  openHandshake();
  await start();
  await new Promise((r) => setTimeout(r, 20));

  expect(statuses.at(-1)).toBe("listening");
  expect(ends()).toHaveLength(0);
  finish(mic); // and a mic lost later still ends it
  await until(() => statuses.at(-1) === "done");
  expect(ends()).toHaveLength(1);
});
