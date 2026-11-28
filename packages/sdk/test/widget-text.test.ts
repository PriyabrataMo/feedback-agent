import { expect, test } from "bun:test";
import { refusalMessage } from "../src/refusals";
import {
  clock,
  elapsedLabel,
  mediaMessage,
  parseAccent,
  sideOf,
} from "../src/widget-text";

test("each failure to get the tab or the microphone names its cause and the fix", () => {
  expect(mediaMessage("screen", "NotAllowedError")).toBe(
    "You didn't share the tab. Click Start recording and choose “This tab”.",
  );
  expect(mediaMessage("mic", "NotAllowedError")).toBe(
    "Microphone is blocked. Click the icon at the left of the address bar, allow the microphone, then try again.",
  );
  expect(mediaMessage("mic", "NotFoundError")).toMatch(
    /No microphone was found/,
  );
  expect(mediaMessage("mic", "NotReadableError")).toMatch(
    /busy in another app/,
  );
  expect(mediaMessage("mic", "Weird")).toMatch(/couldn't use the microphone/);
  expect(mediaMessage("screen", "NotReadableError")).toMatch(
    /couldn't start the screen share/,
  );
  // the two messages are different, so a person can tell which permission failed
  expect(mediaMessage("screen", "NotAllowedError")).not.toBe(
    mediaMessage("mic", "NotAllowedError"),
  );
});

test("a site that is not allowed is told so, not 'Something went wrong'", () => {
  expect(refusalMessage(403, "origin_not_allowed")).toMatch(
    /isn't allowed to send reports/,
  );
  expect(refusalMessage(429, "ip_limited")).toMatch(/several reports/);
  expect(refusalMessage(500)).toBe("Please try again.");
});

test("the clock reads 0:42 of 3:00", () => {
  expect(clock(42)).toBe("0:42");
  expect(clock(180)).toBe("3:00");
  expect(clock(-5)).toBe("0:00");
  expect(elapsedLabel(42, 180)).toBe("0:42 of 3:00");
  expect(elapsedLabel(42)).toBe("0:42");
});

test("data-color takes a hex colour and picks text that reads on it", () => {
  expect(parseAccent("#111")).toEqual({ bg: "#111111", fg: "#fff" });
  expect(parseAccent("#FFD60A")).toEqual({ bg: "#FFD60A", fg: "#111" }); // a light accent gets dark text
  expect(parseAccent("#0c66e4")?.fg).toBe("#fff");
  for (const bad of [
    "red",
    "rgb(0,0,0)",
    "#12",
    "#1234567",
    "url(x)",
    "#111; background:red",
    "",
    undefined,
  ]) {
    expect(parseAccent(bad)).toBeNull();
  }
});

test("data-position is left or right", () => {
  expect(sideOf("left")).toBe("left");
  expect(sideOf("right")).toBe("right");
  expect(sideOf("middle")).toBe("right");
  expect(sideOf(undefined)).toBe("right");
});
