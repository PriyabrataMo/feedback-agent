import { expect, test } from "bun:test";
import {
  assigneeName,
  assigneeOptions,
  triageDone,
} from "../src/components/app/triage";
import type { Member } from "../src/lib/platform";

const member = (
  userId: string,
  name: string | null,
  email: string,
): Member => ({
  userId,
  name,
  email,
  role: "member",
  pictureUrl: null,
  joinedAt: "2040-01-01T00:00:00Z",
});
const members = [
  member("usr_b", "Bea", "bea@example.test"),
  member("usr_a", null, "al@example.test"),
];

test("an assignee is named by the member's name, their email, or as a former member", () => {
  expect(assigneeName(members, "usr_b")).toBe("Bea");
  expect(assigneeName(members, "usr_a")).toBe("al@example.test");
  expect(assigneeName(members, "usr_gone")).toBe("Former member");
  expect(assigneeName(members, null)).toBe("Unassigned");
});

test("the assignee menu lists the caller first, then by name, then nobody", () => {
  expect(assigneeOptions(members, "usr_b").map((o) => o.label)).toEqual([
    "Bea (you)",
    "al@example.test",
    "Unassigned",
  ]);
});

test("a triage change says what it did, and for how many", () => {
  expect(triageDone({ triage: "in_progress" }, members)).toBe(
    "State set to In progress",
  );
  expect(triageDone({ priority: null }, members, 3)).toBe(
    "Priority set to No priority for 3 sessions",
  );
  expect(triageDone({ assigneeId: "usr_b" }, members, 1)).toBe(
    "Assigned to Bea for 1 session",
  );
  expect(triageDone({ assigneeId: null }, members)).toBe("Unassigned");
});
