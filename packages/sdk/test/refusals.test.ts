import { describe, expect, test } from "bun:test";
import { refusalMessage } from "../src/refusals";

describe("refusalMessage", () => {
  test("each limit the API names gets its own words", () => {
    const words = ["ip_limited", "org_daily_limit", "capacity"].map((code) =>
      refusalMessage(code === "capacity" ? 503 : 429, code),
    );
    expect(new Set(words).size).toBe(3);
    expect(words[0]).toContain("this network");
    expect(words[1]).toContain("tomorrow");
  });
  test("a site the key does not allow is told so, and who can fix it", () => {
    const words = refusalMessage(403, "origin_not_allowed");
    expect(words).toContain("isn't allowed to send reports");
    expect(words).toContain("add it in Showbug");
  });
  test("a request that got no answer says so, and that the site may not be allowed", () => {
    // What a page sees when the browser stops the request (the origin is on no project): no status, no code.
    const words = refusalMessage();
    expect(words).toContain("couldn't reach Showbug");
    expect(words).toContain("allowed in Showbug");
    expect(refusalMessage(undefined, undefined)).toBe(words);
  });
  test("without a known code the status decides", () => {
    expect(refusalMessage(429, "rate_limited")).toContain("Too many reports");
    expect(refusalMessage(429)).toContain("Too many reports");
    expect(refusalMessage(401, "invalid_key")).toContain("turned off");
    expect(refusalMessage(500)).toBe("Please try again.");
    expect(refusalMessage(502, "realtime_unavailable")).toBe(
      "Please try again.",
    );
  });
});
