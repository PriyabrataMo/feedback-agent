import { expect, test } from "bun:test";
import type { Me, Role } from "../src/lib/platform";
import {
  type Query,
  pageQueries,
  prefetchable,
} from "../src/lib/query/queries";

const MINE = "org_mine";
const THEIRS = "org_theirs";

function me(role: Role): Me {
  return {
    user: {
      id: "usr_1",
      email: "ann@example.com",
      name: "Ann",
      pictureUrl: null,
    },
    orgs: [{ id: MINE, name: "Mine", slug: "mine", status: "active", role }],
  } as Me;
}

/** Every dashboard page's reads for one organisation. */
const pages = (o: string): Query<unknown>[][] => [
  pageQueries.shell(o),
  pageQueries.projects(o),
  pageQueries.sessions(o),
  pageQueries.session(o, "ses_1"),
  pageQueries.members(o),
  pageQueries.settings(o),
  pageQueries.project(o, "prj_1"),
  pageQueries.integrations(o, "prj_1"),
  pageQueries.connections(o),
  pageQueries.tokens(o),
];
const ahead = (queries: Query<unknown>[], who: Me | undefined) =>
  queries.filter((q) => prefetchable(q, who)).map((q) => q.key.join("/"));

test("nothing of an organisation the person is not in is read ahead: the API would refuse it after the page was sent", () => {
  for (const queries of pages(THEIRS)) {
    expect(ahead(queries, me("owner"))).toEqual(["me"]);
  }
});

test("a member's pages are read ahead, but not what their role may not read", () => {
  expect(ahead(pageQueries.members(MINE), me("viewer"))).toEqual([
    "me",
    `org/${MINE}/members`,
  ]);
  expect(ahead(pageQueries.members(MINE), me("admin"))).toEqual([
    "me",
    `org/${MINE}/members`,
    `org/${MINE}/invites`,
  ]);
  for (const queries of pages(MINE)) {
    expect(ahead(queries, me("owner"))).toHaveLength(queries.length);
  }
});

test("when who the person is could not be read, only the role-gated reads are left out", () => {
  expect(ahead(pageQueries.settings(MINE), undefined)).toEqual([
    "me",
    `org/${MINE}/members`,
  ]);
  expect(ahead(pageQueries.shell(MINE), undefined)).toHaveLength(4);
});
