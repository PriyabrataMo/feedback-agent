import type { Page } from "@playwright/test";
import { call, createProject, record } from "../support/api";
import { expect, test } from "../support/fixtures";

// WCAG 1.4.10 Reflow: at 320 CSS px (a phone, or 1280 px at 400% zoom) a page scrolls one way only.

const ORIGIN = "https://shop.test";
const LONG = "Checkout-and-payments-service-for-the-european-storefront";

/**
 * How far the page reaches past the right edge of the window, and what sticks out (for the failure message):
 * elements past the edge that no scroll box of their own holds.
 */
const overflow = (page: Page) =>
  page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    const held = (el: Element) => {
      for (
        let up = el.parentElement;
        up && up !== document.body;
        up = up.parentElement
      )
        if (getComputedStyle(up).overflowX !== "visible") return true;
      return false;
    };
    const out = Array.from(document.querySelectorAll("body *"))
      .filter(
        (el) => el.getBoundingClientRect().right > width + 0.5 && !held(el),
      )
      .slice(0, 5)
      .map((el) =>
        `${el.tagName.toLowerCase()}.${el.className} "${el.textContent?.slice(0, 40)}"`.slice(
          0,
          160,
        ),
      );
    return { by: document.documentElement.scrollWidth - width, out };
  });

test.use({ viewport: { width: 320, height: 800 }, colorScheme: "light" });

test("no page scrolls sideways at 320 px @local", async ({ owner, hook }) => {
  const { page, org, user, dash } = owner;
  const shop = await createProject(user.token, org.id, LONG, [
    `https://${"storefront-".repeat(4)}example.test`,
  ]);
  await createProject(user.token, org.id, `${LONG}-second`, [ORIGIN]);
  await record(shop, { url: `${ORIGIN}/${"cart/".repeat(12)}`, userId: LONG });
  await call(`/orgs/${org.id}/projects/${shop.id}/integrations/webhook`, {
    token: user.token,
    method: "POST",
    body: { url: `${hook.url}/${"deliveries-".repeat(8)}` },
  });

  const pages = [
    dash,
    `${dash}/sessions`,
    `${dash}/sessions?status=ended&range=7&q=cart`,
    `${dash}/projects/${shop.id}`,
    `${dash}/projects/${shop.id}/integrations`,
    `${dash}/members`,
    `${dash}/settings`,
    `${dash}/settings/tokens`,
    "/docs",
    "/docs/rest-api",
    "/docs/quick-start",
  ];
  const wide: Record<string, unknown> = {};
  for (const path of pages) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    const { by, out } = await overflow(page);
    if (by > 0) wide[path] = { by, out };
  }
  expect(wide).toEqual({});
});
