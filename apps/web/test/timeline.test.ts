import { expect, test } from "bun:test";
import { normalizeSteps } from "../src/components/session-playback/timeline";

test("a step the model numbered is not numbered twice", () => {
  expect(
    normalizeSteps([
      "1. Open Zoho in Chrome on a Mac.",
      "2) Click Save",
      " 10.  Done",
    ]),
  ).toEqual(["Open Zoho in Chrome on a Mac.", "Click Save", "Done"]);
});

test("only a leading list number is removed", () => {
  expect(
    normalizeSteps(["Open 2 tabs", "2024. A year", "Go to step 3. Then stop"]),
  ).toEqual(["Open 2 tabs", "2024. A year", "Go to step 3. Then stop"]);
});

test("steps can be strings or small objects; blanks and junk are dropped", () => {
  expect(
    normalizeSteps([
      { text: "3. Click Export" },
      { step: "Wait" },
      "",
      "  ",
      7,
      null,
      {},
    ]),
  ).toEqual(["Click Export", "Wait"]);
  expect(normalizeSteps(undefined)).toEqual([]);
});

import {
  buildTimeline,
  cleanConsole,
} from "../src/components/session-playback/timeline";

test("a console call that styles its text is shown as the text", () => {
  expect(
    cleanConsole(
      "%cDownload the React DevTools for a better development experience: https://react.dev/link/react-devtools font-weight:bold",
    ),
  ).toBe(
    "Download the React DevTools for a better development experience: https://react.dev/link/react-devtools",
  );
  expect(
    cleanConsole("%cwarn%c text color: red; font-weight: bold color:blue"),
  ).toBe("warn text");
  expect(cleanConsole("Loaded: 3 items")).toBe("Loaded: 3 items"); // no %c, nothing is removed
  expect(cleanConsole("100%c")).toBe("100"); // a stray marker goes, whatever follows it
});

test("a network row keeps its parts, so the page can show the status as a column", () => {
  const items = buildTimeline(
    [],
    {
      networkRequests: [
        {
          method: "POST",
          url: "https://shop.test/api/pay",
          status: 500,
          durationMs: 412,
          at: 2000,
        },
        { url: "https://shop.test/x", at: 1500 },
      ],
      consoleLogs: [
        { level: "log", message: "%cHi font-weight:bold", at: 1000 },
      ],
    },
    1000,
  );
  expect(items.map((i) => i.kind)).toEqual([
    "console-log",
    "network-request",
    "failed-request",
  ]);
  expect(items[0]?.title).toBe("Hi");
  expect(items[2]?.request).toEqual({
    method: "POST",
    url: "https://shop.test/api/pay",
    status: 500,
    durationMs: 412,
  });
  expect(items[1]?.request).toMatchObject({ method: "GET", status: 0 });
});
