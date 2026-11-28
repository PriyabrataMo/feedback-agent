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
  test("without a known code the status decides", () => {
    expect(refusalMessage(429, "rate_limited")).toContain("Too many reports");
    expect(refusalMessage(429)).toContain("Too many reports");
    expect(refusalMessage(401, "invalid_key")).toContain("turned off");
    expect(refusalMessage(500)).toBe("Please try again.");
    expect(refusalMessage()).toBe("Please try again.");
  });
});
