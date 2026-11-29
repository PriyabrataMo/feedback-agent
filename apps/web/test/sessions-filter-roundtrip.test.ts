import { expect, test } from "bun:test";
import { random } from "./server-kit";
import { READABLE_PARAMS } from "../src/lib/query/queries";
import {
  FILTER_KEYS,
  MAX_SEARCH,
  PAGE_SIZE,
  filterHref,
  forProjects,
  isNarrowed,
  parseFilter,
  sameFilter,
  sessionsQuery,
  type SessionFilter,
} from "../src/lib/sessions-filter";

/** Each key's real values and some that only look like them. */
const VALUES: Record<string, readonly string[]> = {
  project: [
    "prj_1",
    "prj_2",
    "PRJ-3",
    "x".repeat(64),
    "x".repeat(65),
    "_p",
    "../p",
    "p q",
  ],
  status: ["active", "ended", "abandoned", "Active", "deleted"],
  triage: [
    "new",
    "triaged",
    "in_progress",
    "resolved",
    "ignored",
    "open",
    "closed",
  ],
  assignee: ["me", "none", "usr_1", "usr 1", "-x"],
  priority: ["urgent", "high", "medium", "low", "none", "p1"],
  range: ["1", "7", "30", "90", "-1", "7d"],
  order: ["asc", "desc", "ASC"],
  // Names the list's own requests use, never taken from the address.
  cursor: ["abc", "a/b"],
  limit: ["5", "1000"],
  from: ["2026-01-01T00:00:00.000Z"],
  token: ["sbp_x"],
};
const TEXT = [
  ...[
    "cart",
    "a b",
    " ",
    "é",
    "😀",
    "%",
    "+",
    "&",
    "=",
    "#",
    "?",
    "/",
    "'",
    '"',
    "<b>",
  ],
  ...["\u0000", "\n", "\t", "\r", "\u007f", "\u0085", "​", " ", " ", "﻿"],
];

function address(r: ReturnType<typeof random>) {
  const text = () => {
    const bits = Array.from({ length: 1 + r.int(6) }, () => r.pick(TEXT));
    // Now and then past the cap.
    return (r.int(8) ? "" : "x".repeat(90 + r.int(20))) + bits.join("");
  };
  const params = new URLSearchParams();
  for (const name of [...Object.keys(VALUES), "q"]) {
    if (r.int(2)) continue;
    for (let n = 1 + r.int(2); n > 0; n--)
      params.append(
        name,
        name === "q" || !r.int(5) ? text() : r.pick(VALUES[name]!),
      );
  }
  return params;
}

/** How the server sees an address: Next's searchParams, an array for a repeated name. */
const asNext = (params: URLSearchParams) => {
  const all: Record<string, string | string[]> = {};
  for (const name of new Set(params.keys())) {
    const values = params.getAll(name);
    all[name] = values.length > 1 ? values : values[0]!;
  }
  return all;
};
const parse = (params: URLSearchParams) =>
  parseFilter((name) => params.get(name));
const opened = (href: string) =>
  parse(new URLSearchParams(href.split("?")[1] ?? ""));

test("any address the dashboard is opened with means one filter, and the list it asks for is one the proxy lets through", () => {
  const r = random(7);
  let roundTrips = 0;
  let cut = 0;
  let before: SessionFilter = {};
  for (let i = 0; i < 5000; i++) {
    const params = address(r);
    const filter = parse(params);
    const record = asNext(params);
    expect(parseFilter((name) => record[name])).toEqual(filter);

    const sent = new URLSearchParams(sessionsQuery(filter, 1_780_000_000_000));
    expect(sent.get("limit")).toBe(String(PAGE_SIZE));
    expect(new Set(sent.keys()).size).toBe([...sent.keys()].length);
    for (const [name, value] of sent) {
      expect(READABLE_PARAMS[name]?.test(value), `${name}=${value}`).toBe(true);
    }
    for (const name of ["cursor", "token"]) expect(sent.has(name)).toBe(false);
    expect(sent.get("from") === null).toBe(!filter.range);

    // A saved view's link opens exactly that view, unless its search text was cut at the cap.
    const raw = (params.get("q") ?? "").replace(/\p{Cc}/gu, "").trim();
    if (raw.length <= MAX_SEARCH) {
      const href = filterHref("org_1", filter);
      expect(opened(href), href).toEqual(filter);
      expect(sameFilter(opened(href), filter)).toBe(true);
      roundTrips++;
    } else {
      expect(filter.q!.length).toBe(MAX_SEARCH);
      cut++;
    }

    expect(sameFilter(filter, before)).toBe(
      filterHref("o", filter) === filterHref("o", before),
    );
    expect(isNarrowed(filter)).toBe(
      FILTER_KEYS.some((key) => key !== "order" && filter[key] !== undefined),
    );
    const projects = [{ id: "prj_1" }];
    const scoped = forProjects(filter, projects);
    expect(scoped.project === undefined || scoped.project === "prj_1").toBe(
      true,
    );
    expect({ ...scoped, project: undefined }).toEqual({
      ...filter,
      project: undefined,
    });
    before = filter;
  }
  expect(roundTrips).toBeGreaterThan(3000);
  expect(cut).toBeGreaterThan(100);
});
