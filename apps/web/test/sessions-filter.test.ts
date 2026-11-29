import { expect, test } from "bun:test";
import {
  Q,
  READABLE,
  READABLE_PARAMS,
  pageUrl,
  queriesForHref,
} from "../src/lib/query/queries";
import {
  MAX_SEARCH,
  PAGE_SIZE,
  forProjects,
  isNarrowed,
  parseFilter,
  sessionsQuery,
} from "../src/lib/sessions-filter";

const read = (query: string) => {
  const params = new URLSearchParams(query);
  return (name: string) => params.get(name);
};

test("only a project of the organisation narrows the list; any other is left out", () => {
  const mine = [{ id: "prj_1" }, { id: "prj_2" }];
  expect(forProjects({ project: "prj_2", status: "ended" }, mine)).toEqual({
    project: "prj_2",
    status: "ended",
  });
  expect(forProjects({ project: "prj_nope", status: "ended" }, mine)).toEqual({
    status: "ended",
  });
  expect(forProjects({ q: "cart" }, [])).toEqual({ q: "cart" });
});

test("an address means a filter, and anything unknown or malformed is left out", () => {
  expect(
    parseFilter(
      read("project=prj_1&status=ended&range=7&q=cart&order=asc&utm=x"),
    ),
  ).toEqual({
    project: "prj_1",
    status: "ended",
    range: "7",
    q: "cart",
    order: "asc",
  });
  expect(parseFilter(read(""))).toEqual({});
  expect(
    parseFilter(
      read("project=../x&status=cancelled&range=90&q=%20%20&order=desc"),
    ),
  ).toEqual({});
  // Newest first is the default, so it is never part of a filter.
  expect(parseFilter(read("order=desc"))).toEqual({});
});

test("search text is trimmed, cleaned of control characters and capped", () => {
  expect(parseFilter(read("q=%20cart%20")).q).toBe("cart");
  expect(parseFilter(read("q=ca%00rt%07")).q).toBe("cart");
  expect(parseFilter(read(`q=${"x".repeat(500)}`)).q).toHaveLength(MAX_SEARCH);
  // Characters that mean something to a regular expression are just text here.
  expect(parseFilter(read("q=a.c%28%24")).q).toBe("a.c($");
});

test("the server and the browser derive the same filter, and so the same cache key", () => {
  const address = "status=ended&q=%20cart%20&range=7&order=asc&project=prj_1";
  const browser = parseFilter(read(address));
  // What a page receives on the server: a record, whose values may be lists.
  const server = parseFilter(
    (name) =>
      ({
        status: ["ended", "ignored"],
        q: " cart ",
        range: "7",
        order: "asc",
        project: "prj_1",
      })[name],
  );
  expect(server).toEqual(browser);
  expect(Q.sessionList("org_1", server).key).toEqual(
    Q.sessionList("org_1", browser).key,
  );
});

test("every part of the filter is in the cache key, and the time is not", () => {
  const keys = [
    {},
    { project: "prj_1" },
    { status: "ended" as const },
    { range: "7" as const },
    { q: "cart" },
    { order: "asc" as const },
  ].map((filter) => JSON.stringify(Q.sessionList("org_1", filter).key));
  expect(new Set(keys).size).toBe(keys.length);
  expect(keys.every((key) => key.startsWith('["org","org_1","sessions"'))).toBe(
    true,
  );
  // "Last 7 days" moves; the key says "7", not when it was asked.
  expect(JSON.stringify(Q.sessionList("org_1", { range: "7" }).key)).toBe(
    JSON.stringify(Q.sessionList("org_1", { range: "7" }).key),
  );
  expect(Q.sessionList("org_1", {}).key).not.toEqual(
    Q.sessionList("org_2", {}).key,
  );
});

test("a range becomes a start time at the minute, and the rest goes to the API as it is", () => {
  const now = Date.parse("2040-01-15T12:00:45.678Z");
  const query = new URLSearchParams(
    sessionsQuery(
      {
        project: "prj_1",
        status: "abandoned",
        q: "a b",
        order: "asc",
        range: "7",
      },
      now,
    ),
  );
  expect(Object.fromEntries(query)).toEqual({
    limit: String(PAGE_SIZE),
    project: "prj_1",
    status: "abandoned",
    q: "a b",
    order: "asc",
    from: "2040-01-08T12:00:00.000Z",
  });
  expect(sessionsQuery({}, now)).toBe(`limit=${PAGE_SIZE}`);
});

test("the site's proxy accepts every parameter the list sends, and refuses what it should not", () => {
  const sent = new URLSearchParams(
    sessionsQuery({
      project: "prj_1",
      status: "ended",
      triage: "open",
      assignee: "usr_1",
      priority: "none",
      q: "cart / (checkout) 100%",
      order: "asc",
      range: "30",
    }),
  );
  sent.set("cursor", "WyIyMDQwLTAxLTE1VDEyOjAwOjAwKzAwOjAwIiwic2VzXzEiXQ");
  for (const [name, value] of sent) {
    expect(READABLE_PARAMS[name]?.test(value), `${name}=${value}`).toBe(true);
  }
  const refused: [string, string][] = [
    ["status", "cancelled"],
    ["triage", "done"],
    ["assignee", "../me"],
    ["priority", "p0"],
    ["project", "../orgs"],
    ["q", "a\u0000b"],
    ["q", ""],
    ["q", "x".repeat(101)],
    ["from", "yesterday"],
    ["to", "2040-01-15"],
    ["order", "sideways"],
    ["limit", "1e3"],
    ["cursor", "a/b"],
  ];
  for (const [name, value] of refused) {
    expect(READABLE_PARAMS[name]?.test(value), `${name}=${value}`).toBe(false);
  }
  // Nothing else is forwarded, and the list is still the one read that takes them.
  expect(Object.keys(READABLE_PARAMS).sort()).toEqual([
    "assignee",
    "cursor",
    "from",
    "limit",
    "order",
    "priority",
    "project",
    "q",
    "status",
    "to",
    "triage",
  ]);
  expect(READABLE.some((shape) => shape.test("/orgs/org_1/sessions"))).toBe(
    true,
  );
});

test("the next page is the same path with a cursor", () => {
  expect(pageUrl("/orgs/o/sessions?limit=50")).toBe(
    "/orgs/o/sessions?limit=50",
  );
  expect(pageUrl("/orgs/o/sessions?limit=50", "abc_-")).toBe(
    "/orgs/o/sessions?limit=50&cursor=abc_-",
  );
  expect(pageUrl("/orgs/o/sessions", "a b")).toBe(
    "/orgs/o/sessions?cursor=a%20b",
  );
});

test("the list is read a page at a time, and the project cards are not", () => {
  expect(Q.sessionList("org_1", {}).paged).toBe(true);
  expect(Q.sessions("org_1").paged).toBeUndefined();
  // Hovering the Sessions link warms the first page of the default list, in the shape the page reads.
  const warmed = queriesForHref("/dashboard/org_1/sessions");
  expect(warmed.some((q) => q.paged)).toBe(true);
  expect(warmed.map((q) => q.key)).toContainEqual(
    Q.sessionList("org_1", {}).key,
  );
});

test("only a filter that narrows makes an empty list 'no match'", () => {
  expect(isNarrowed({})).toBe(false);
  expect(isNarrowed({ order: "asc" })).toBe(false);
  for (const filter of [
    { project: "prj_1" },
    { status: "active" as const },
    { range: "1" as const },
    { q: "x" },
  ]) {
    expect(isNarrowed(filter)).toBe(true);
  }
});
