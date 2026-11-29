import { expect, type Page } from "@playwright/test";

/**
 * The reporters of the rows on screen, in the order shown. A test names its sessions by reporter. The column is
 * found by its header: the table has gained a column before, and a position would quietly read another one. Only the
 * table on screen counts: the router keeps the page it came from mounted, hidden, and that may have a table too.
 */
export const inOrder = (page: Page) => column(page, "Reporter");

/** The text of one column of the sessions table, found by its header, in the order of the rows (textContent: a
 * narrow list keeps a column's words for screen readers only, and they still count). Only the visible table with a
 * Reporter column is read: the router keeps the previous page mounted but hidden, and the Insights page has a table
 * of its own. */
export const column = (page: Page, header: string) => async () => {
  const table = page.locator("table:visible").filter({
    has: page.locator("thead th", { hasText: /^Reporter$/ }),
  });
  if ((await table.count()) !== 1) return [];
  const heads = await table.locator("thead th").allTextContents();
  const at = heads.findIndex((head) => head.trim() === header) + 1;
  if (!at) return [];
  return (
    await table.locator(`tbody tr td:nth-child(${at})`).allTextContents()
  ).map((text) => text.trim());
};

export const reporters = (page: Page) => async () =>
  (await inOrder(page)()).sort();

/** These rows, in any order, once the list has settled on them. */
export async function expectRows(page: Page, names: string[]) {
  await expect.poll(reporters(page)).toEqual([...names].sort());
}

/** The query string as an object, so the tests do not depend on the order the filters were added in. */
export const query = (page: Page) => () =>
  Object.fromEntries(new URL(page.url()).searchParams);
