import { expect, test } from "bun:test";
import { actorLabel } from "../src/lib/audit-text";
import {
  deletedPath,
  parseDays,
  plural,
  readDeleted,
} from "../src/lib/retention";

const RANGE = { min: 7, max: 365 };

test("the retention field holds a whole number of days inside the range", () => {
  for (const text of ["7", "30", " 90 ", "365", "0090"]) {
    expect(parseDays(text, RANGE)).toEqual({ ok: true, days: Number(text) });
  }
  const refused = {
    ok: false,
    error: "Enter a whole number of days from 7 to 365.",
  };
  // Below, above, not whole, not plain digits, empty: a number input hands over every one of these.
  for (const text of [
    "6",
    "366",
    "7.5",
    "1e2",
    "-30",
    "+30",
    "",
    "   ",
    "abc",
    "３０",
    "99999",
  ]) {
    expect(parseDays(text, RANGE)).toEqual(refused);
  }
});

test("the range in the message is the one the API gave", () => {
  expect(parseDays("1", { min: 14, max: 180 })).toEqual({
    ok: false,
    error: "Enter a whole number of days from 14 to 180.",
  });
});

test("a count of days is worded for one and for many", () => {
  expect(plural(1, "day")).toBe("1 day");
  expect(plural(7, "day")).toBe("7 days");
  expect(plural(0, "day")).toBe("0 days");
});

test("a deletion lands on a page that carries only an id and a date", () => {
  const until = "2040-01-22T12:00:00+00:00";
  const path = deletedPath("org_abc123", until);
  expect(path.startsWith("/dashboard/deleted?")).toBe(true);
  expect(path).not.toContain("+"); // an offset's plus sign would read back as a space
  const params = Object.fromEntries(new URL(path, "http://x").searchParams);
  expect(readDeleted(params)).toEqual({ org: "org_abc123", until });
  expect(
    readDeleted({ org: "org_abc123", until: "2040-01-22T12:00:00Z" }),
  ).toEqual({ org: "org_abc123", until: "2040-01-22T12:00:00Z" });
});

test("a crafted link cannot put anything but an id and a date on that page", () => {
  const nothing = { org: null, until: null };
  expect(readDeleted({})).toEqual(nothing);
  expect(
    readDeleted({
      org: "<script>alert(1)</script>",
      until: "Your account is compromised, call 555-0100",
    }),
  ).toEqual(nothing);
  expect(
    readDeleted({ org: "x".repeat(65), until: "2040-13-45T99:99:99Z" }),
  ).toEqual(nothing);
  expect(
    readDeleted({ org: "../etc", until: "2040-01-22T12:00:00Z<b>" }),
  ).toEqual(nothing);
  // A repeated parameter arrives as an array: neither is taken.
  expect(
    readDeleted({ org: ["org_a", "org_b"], until: ["2040-01-22T12:00:00Z"] }),
  ).toEqual(nothing);
});

test("an audit event says who made the change", () => {
  const people = new Map([["usr_1", "Dana"]]);
  expect(actorLabel({ type: "user", id: "usr_1" }, people)).toBe("Dana");
  expect(actorLabel({ type: "user", id: "usr_gone" }, people)).toBe(
    "Former member",
  );
  // The worker's own jobs and the operator's are not people, and must never read as a former member.
  expect(actorLabel({ type: "system", id: "retention" }, people)).toBe(
    "System",
  );
  expect(actorLabel({ type: "operator", id: "cli" }, people)).toBe("Operator");
  expect(actorLabel({ type: "sdk", id: "pk_x" }, people)).toBe("System");
  expect(actorLabel(null, people)).toBe("System");
});
