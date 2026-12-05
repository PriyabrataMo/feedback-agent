import { expect, test } from "bun:test";
import { untriagedHref } from "../src/lib/insights";
import { parseFilter } from "../src/lib/sessions-filter";

const filterOf = (href: string) => {
  const params = new URL(href, "https://app.example").searchParams;
  return parseFilter((key) => params.get(key));
};

test("the Untriaged figure opens the reports it counts: ended and still new", () => {
  expect(filterOf(untriagedHref("org_1"))).toMatchObject({
    status: "ended",
    triage: "new",
  });
  expect(filterOf(untriagedHref("org_1", "prj_2"))).toMatchObject({
    status: "ended",
    triage: "new",
    project: "prj_2",
  });
});
