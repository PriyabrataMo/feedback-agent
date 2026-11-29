import { expect, test } from "bun:test";
import { errorMessage, waitInWords } from "../src/lib/platform";

test("a wait is put in words, rounded up", () => {
  expect(waitInWords(1)).toBe("1 second");
  expect(waitInWords(0.2)).toBe("1 second");
  expect(waitInWords(42)).toBe("42 seconds");
  expect(waitInWords(60)).toBe("1 minute");
  expect(waitInWords(61)).toBe("2 minutes");
  expect(waitInWords(42 * 60 - 5)).toBe("42 minutes");
  expect(waitInWords(3600)).toBe("60 minutes");
  expect(waitInWords(119 * 60)).toBe("119 minutes");
  expect(waitInWords(3 * 3600)).toBe("3 hours");
});

test("a rate limit says how long to wait when the API said so (Retry-After)", () => {
  expect(errorMessage("rate_limited", 2520)).toBe(
    "Too many requests. Try again in 42 minutes.",
  );
  expect(errorMessage("rate_limited", 59)).toBe(
    "Too many requests. Try again in 59 seconds.",
  );
  // Without a Retry-After there is nothing better to say than the plain message.
  expect(errorMessage("rate_limited")).toBe(
    "Too many requests. Wait a moment and try again.",
  );
  expect(errorMessage("rate_limited", null)).toBe(
    "Too many requests. Wait a moment and try again.",
  );
  expect(errorMessage("invite_limit", 30)).toBe(
    "Too many invites are pending. Revoke one first.",
  );
});
