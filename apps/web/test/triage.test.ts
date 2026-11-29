import { expect, test } from "bun:test";
import { READABLE } from "../src/lib/query/queries";
import {
  FILTER_KEYS,
  filterHref,
  isNarrowed,
  parseFilter,
  sameFilter,
  sessionsQuery,
} from "../src/lib/sessions-filter";
import { describeAction } from "../src/lib/audit-text";
import { stateForKey, triageOf } from "../src/lib/triage";

const read = (query: string) => {
  const params = new URLSearchParams(query);
  return (name: string) => params.get(name);
};

test("the triage filters are read from the address, and a bad value is left out", () => {
  expect(parseFilter(read("triage=open&assignee=me&priority=none"))).toEqual({
    triage: "open",
    assignee: "me",
    priority: "none",
  });
  expect(parseFilter(read("assignee=usr_1&priority=urgent"))).toEqual({
    assignee: "usr_1",
    priority: "urgent",
  });
  expect(parseFilter(read("triage=done&assignee=../x&priority=p0"))).toEqual(
    {},
  );
  expect(isNarrowed({ triage: "new" })).toBe(true);
  expect(isNarrowed({ assignee: "none" })).toBe(true);
});

test("the API gets the triage filters as they are", () => {
  const sent = new URLSearchParams(
    sessionsQuery({
      triage: "in_progress",
      assignee: "none",
      priority: "high",
    }),
  );
  expect(sent.get("triage")).toBe("in_progress");
  expect(sent.get("assignee")).toBe("none");
  expect(sent.get("priority")).toBe("high");
});

test("a saved view links to the list with its filters, and is current only for exactly them", () => {
  const view = { triage: "open", assignee: "me", range: "7" } as const;
  const href = filterHref("org_1", view);
  expect(href).toBe(
    "/dashboard/org_1/sessions?triage=open&assignee=me&range=7",
  );
  // Opening the link reads back the same filter, so the sidebar marks the view as the page.
  const back = parseFilter(read(href.split("?")[1]!));
  expect(sameFilter(back, view)).toBe(true);
  expect(sameFilter({ ...back, q: "cart" }, view)).toBe(false);
  expect(sameFilter({}, {})).toBe(true);
  expect(filterHref("org_1", {})).toBe("/dashboard/org_1/sessions");
  // Every key the API keeps in a view is one the address writes.
  expect([...FILTER_KEYS].sort()).toEqual([
    "assignee",
    "order",
    "priority",
    "project",
    "q",
    "range",
    "status",
    "triage",
  ]);
});

test("a session from before triage is new; the digit keys pick the states in order", () => {
  expect(triageOf({})).toBe("new");
  expect(triageOf({ triage: "resolved" })).toBe("resolved");
  expect(["1", "2", "3", "4", "5", "6"].map(stateForKey)).toEqual([
    "new",
    "triaged",
    "in_progress",
    "resolved",
    "ignored",
    undefined,
  ]);
});

test("the browser may read the views and the triage counts", () => {
  for (const path of ["/orgs/org_1/views", "/orgs/org_1/sessions/counts"])
    expect(
      READABLE.some((shape) => shape.test(path)),
      path,
    ).toBe(true);
  expect(READABLE.some((shape) => shape.test("/orgs/org_1/views/viw_1"))).toBe(
    false,
  );
});

test("the audit log names the triage and view events", () => {
  expect(describeAction("session.triaged")).toBe("Session triaged");
  expect(describeAction("session.assigned")).toBe("Session assigned");
  expect(describeAction("session.prioritized")).toBe("Session prioritized");
  expect(describeAction("view.created")).toBe("View created");
  expect(describeAction("view.deleted")).toBe("View deleted");
});
