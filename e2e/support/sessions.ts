import { expect, type Page } from "@playwright/test";

/**
 * The reporters of the rows on screen, in the order shown. A test names its sessions by reporter. The column is
 * found by its header: the table has gained a column before, and a position would quietly read another one.
 */
export const inOrder = (page: Page) => column(page, "Reporter");

/** The text of one column, found by its header, in the order of the rows (textContent: a narrow list keeps a
 * column's words for screen readers only, and they still count). */
export const column = (page: Page, header: string) => async () => {
  const heads = await page.locator("thead th").allTextContents();
  const at = heads.findIndex((head) => head.trim() === header) + 1;
  if (!at) return [];
  return (
    await page.locator(`tbody tr td:nth-child(${at})`).allTextContents()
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
