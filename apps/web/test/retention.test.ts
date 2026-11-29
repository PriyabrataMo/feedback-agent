import { expect, test } from "bun:test";
import { actorLabel } from "../src/lib/audit-text";
import {
  SUPPORT_EMAIL,
  deletedPath,
  describeRetention,
  lowers,
  loweringWarning,
  plural,
  readDeleted,
} from "../src/lib/retention";

test("the retention reads as its days, and a longer one an operator set says so", () => {
  expect(describeRetention({ retentionDays: 90, custom: false })).toBe(
    "90 days",
  );
  expect(describeRetention({ retentionDays: 10, custom: false })).toBe(
    "10 days",
  );
  expect(describeRetention({ retentionDays: 180, custom: true })).toBe(
    "Custom: 180 days, set by Showbug",
  );
  expect(describeRetention({ retentionDays: 365, custom: true })).toBe(
    "Custom: 365 days, set by Showbug",
  );
});

test("lowering the retention is confirmed with what it deletes, raising it or keeping it is not", () => {
  expect(lowers(90, 30)).toBe(true);
  expect(lowers(15, 10)).toBe(true);
  expect(lowers(180, 90)).toBe(true); // from an operator's custom value back to a choice
  expect(lowers(30, 90)).toBe(false);
  expect(lowers(45, 45)).toBe(false);
  expect(loweringWarning(30)).toBe(
    "Reports older than 30 days will be deleted within a day. This can't be undone.",
  );
  expect(loweringWarning(10)).toBe(
    "Reports older than 10 days will be deleted within a day. This can't be undone.",
  );
});

test("longer retention is asked for at the support address", () => {
  expect(SUPPORT_EMAIL).toBe("support@showbugai.com");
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
