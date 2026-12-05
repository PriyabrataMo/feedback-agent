import { expect, test } from "bun:test";
import {
  CONSENT_POINTS,
  type DemoReport,
  canRecord,
  issueMessage,
  pollReport,
  readyToRecord,
  settled,
} from "../src/app/demo/_lib/demo";
import { demoEnabled, demoHref } from "../src/lib/demo-enabled";

const CHROME =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
const capture = { getDisplayMedia: () => {} };

// --- the consent gate ---------------------------------------------------------------------------------

test("the visitor is told the four things before recording", () => {
  const text = CONSENT_POINTS.join(" ");
  expect(text).toContain("this browser tab only");
  expect(text).toContain("public GitHub issue");
  expect(text).toContain("Don't say anything personal");
  expect(text).toContain("deleted within a day");
});

test("the Report button waits for consent, and for Turnstile when it is on", () => {
  const ready = (accepted: boolean, required: boolean, token: string | null) =>
    readyToRecord({
      accepted,
      challengeRequired: required,
      challengeToken: token,
    });
  expect(ready(false, false, null)).toBe(false);
  expect(ready(true, false, null)).toBe(true);
  expect(ready(true, true, null)).toBe(false);
  expect(ready(false, true, "tok")).toBe(false);
  expect(ready(true, true, "tok")).toBe(true);
});

test("only desktop Chrome with tab capture may record", () => {
  expect(canRecord({ userAgent: CHROME, mediaDevices: capture })).toBe(true);
  expect(canRecord({ userAgent: CHROME, mediaDevices: {} })).toBe(false);
  const android =
    CHROME.replace("Macintosh; Intel Mac OS X 10_15_7", "Linux; Android 14") +
    " Mobile";
  expect(canRecord({ userAgent: android, mediaDevices: capture })).toBe(false);
  const firefox =
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.5; rv:133.0) Gecko/20100101 Firefox/133.0";
  expect(canRecord({ userAgent: firefox, mediaDevices: capture })).toBe(false);
  const safari =
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15";
  expect(canRecord({ userAgent: safari, mediaDevices: capture })).toBe(false);
});

test("the demo and its links are on in development, and in production only with a key and an API", () => {
  expect(demoEnabled({ NODE_ENV: "development" })).toBe(true);
  expect(demoEnabled({ NODE_ENV: "production" })).toBe(false);
  expect(
    demoEnabled({ NODE_ENV: "production", DEMO_PUBLIC_KEY: "pk_abcdef" }),
  ).toBe(false);
  expect(
    demoEnabled({
      NODE_ENV: "production",
      DEMO_PUBLIC_KEY: " ",
      PUBLIC_API_URL: "https://api.example.com",
    }),
  ).toBe(false);
  expect(
    demoEnabled({
      NODE_ENV: "production",
      DEMO_PUBLIC_KEY: "pk_abcdef",
      PUBLIC_API_URL: "https://api.example.com",
    }),
  ).toBe(true);
});

test("the live demo link goes to the demo site when DEMO_SITE_URL is set, else to /demo when it is on", () => {
  const site = "https://demo.showbugai.com";
  expect(demoHref({ NODE_ENV: "production", DEMO_SITE_URL: site })).toBe(site);
  expect(demoHref({ NODE_ENV: "production", DEMO_SITE_URL: ` ${site} ` })).toBe(
    site,
  );
  expect(demoHref({ NODE_ENV: "development", DEMO_SITE_URL: site })).toBe(site);
  expect(demoHref({ NODE_ENV: "production" })).toBeNull();
  expect(demoHref({ NODE_ENV: "production", DEMO_SITE_URL: " " })).toBeNull();
  expect(
    demoHref({ NODE_ENV: "production", DEMO_SITE_URL: "javascript:alert(1)" }),
  ).toBeNull();
  expect(demoHref({ NODE_ENV: "development" })).toBe("/demo");
  expect(
    demoHref({
      NODE_ENV: "production",
      DEMO_PUBLIC_KEY: "pk_abcdef",
      PUBLIC_API_URL: "https://api.example.com",
    }),
  ).toBe("/demo");
});

// --- the payoff page --------------------------------------------------------------------------------

function report(over: Partial<DemoReport> = {}): DemoReport {
  return {
    status: "ended",
    title: null,
    summary: null,
    expected: "",
    actual: "",
    reproSteps: [],
    transcript: [],
    consoleErrors: [],
    failedRequests: [],
    browser: "Chrome",
    issue: { status: "pending", url: null, reason: null },
    ...over,
  };
}

/** A clock that only moves when the poller sleeps. */
function fakeTime() {
  let t = 0;
  const slept: number[] = [];
  return {
    slept,
    now: () => t,
    sleep: async (ms: number) => {
      slept.push(ms);
      t += ms;
    },
  };
}

test("polling stops once the summary is written and the issue is filed, and shows every step", async () => {
  const answers = [
    report({ status: "recording" }),
    report({ summary: "The total is wrong" }),
    report({
      summary: "The total is wrong",
      issue: {
        status: "created",
        url: "https://github.com/x/y/issues/1",
        reason: null,
      },
    }),
  ];
  const seen: DemoReport[] = [];
  const time = fakeTime();
  const outcome = await pollReport(
    async () => answers.shift()!,
    (r) => seen.push(r),
    { ...time, intervalMs: 2000, timeoutMs: 60_000 },
  );
  expect(outcome).toBe("settled");
  expect(seen).toHaveLength(3);
  expect(time.slept).toEqual([2000, 2000]);
});

test("polling gives up after the timeout and says delivery is slow", async () => {
  const time = fakeTime();
  let asked = 0;
  const outcome = await pollReport(
    async () => {
      asked++;
      return report({ summary: "Pending forever" });
    },
    () => {},
    { ...time, intervalMs: 2000, timeoutMs: 10_000 },
  );
  expect(outcome).toBe("slow");
  expect(asked).toBe(6); // at 0, 2, 4, 6, 8 and 10 seconds
  expect(issueMessage(report(), true)).toContain("taking longer than usual");
});

test("a failed request is tried again, and a report that is gone ends the polling", async () => {
  const time = fakeTime();
  const answers: (() => Promise<DemoReport | null>)[] = [
    () => Promise.reject(new Error("offline")),
    () => Promise.resolve(null),
  ];
  const outcome = await pollReport(
    () => answers.shift()!(),
    () => {},
    time,
  );
  expect(outcome).toBe("gone");
  expect(time.slept).toHaveLength(1);
});

test("polling stops when the page goes away", async () => {
  const stop = new AbortController();
  const time = fakeTime();
  const outcome = await pollReport(
    async () => {
      stop.abort();
      return report();
    },
    () => {},
    { ...time, signal: stop.signal },
  );
  expect(outcome).toBe("slow");
});

test("what the payoff page says about the issue", () => {
  expect(issueMessage(null, false)).toBe("Filing the public GitHub issue…");
  const created = report({
    issue: { status: "created", url: "https://github.com/x", reason: null },
  });
  expect(issueMessage(created, false)).toContain("public GitHub issue");
  const flagged = report({
    issue: { status: "skipped", url: null, reason: "moderation" },
  });
  expect(issueMessage(flagged, false)).toContain("wasn't filed publicly");
  expect(settled({ ...flagged, summary: "s" })).toBe(true);
  expect(settled(report({ summary: "s" }))).toBe(false); // the issue is still on its way
  expect(settled(created)).toBe(false); // the summary is not written yet
});
