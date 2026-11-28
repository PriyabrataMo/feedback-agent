import { expect, type Page } from "@playwright/test";

/**
 * The reporters of the rows on screen, in the order shown. A test names its sessions by reporter. The column is
 * found by its header: the table has gained a column before, and a position would quietly read another one.
 */
export const inOrder = (page: Page) => async () => {
  const heads = await page.locator("thead th").allInnerTexts();
  const column = heads.findIndex((head) => head.trim() === "Reporter") + 1;
  if (!column) return [];
  return (
    await page.locator(`tbody tr td:nth-child(${column})`).allInnerTexts()
  ).map((name) => name.trim());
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
