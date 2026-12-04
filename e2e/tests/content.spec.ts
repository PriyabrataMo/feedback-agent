import type { Page } from "@playwright/test";
import { expectAccessible } from "../support/axe";
import { expect, test } from "../support/fixtures";

// The blog, comparison and use-case pages: each renders, names itself to search engines and is in the sitemap.

const CANONICAL = "https://showbugai.com";

const PAGES: { path: string; types: string[]; ogImage?: boolean }[] = [
  { path: "/blog", types: ["Blog", "BreadcrumbList"] },
  ...[
    "customer-bug-reports-missing-context",
    "screen-recording-vs-session-replay",
    "customer-bug-reports-to-linear",
    "bug-reporting-widget-privacy-checklist",
    "support-to-engineering-handoff",
  ].map((slug) => ({
    path: `/blog/${slug}`,
    types: ["BlogPosting", "BreadcrumbList"],
    ogImage: true,
  })),
  { path: "/compare", types: ["CollectionPage", "BreadcrumbList"] },
  ...["jam", "bugherd", "marker-io", "usersnap"].map((slug) => ({
    path: `/compare/${slug}`,
    types: ["WebPage", "BreadcrumbList"],
    ogImage: true,
  })),
  ...["saas-product-teams", "b2b-customer-success", "agencies"].map((slug) => ({
    path: `/for/${slug}`,
    types: ["WebPage", "FAQPage", "BreadcrumbList"],
    ogImage: true,
  })),
];

async function jsonLdTypes(page: Page) {
  const blocks = await page
    .locator('script[type="application/ld+json"]')
    .allTextContents();
  return blocks.flatMap((text) => {
    const data = JSON.parse(text);
    return (data["@graph"] ?? [data]).map(
      (node: { "@type": string }) => node["@type"],
    );
  });
}

test("every content page renders with its title, canonical, JSON-LD and social image", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  for (const { path, types, ogImage } of PAGES) {
    await test.step(path, async () => {
      const response = await page.goto(path);
      expect(response?.status()).toBe(200);
      await expect(page).toHaveTitle(/ · Showbug$/);
      await expect(
        page.getByRole("main").getByRole("heading", { level: 1 }),
      ).toBeVisible();
      await expect(page.locator('link[rel="canonical"]')).toHaveAttribute(
        "href",
        `${CANONICAL}${path}`,
      );
      expect(await jsonLdTypes(page)).toEqual(types);

      if (ogImage) {
        const image = `${CANONICAL}${path}/og.png`;
        await expect(page.locator('meta[property="og:image"]')).toHaveAttribute(
          "content",
          image,
        );
        // The image is served by this app, under the same path.
        const png = await request.get(`${path}/og.png`);
        expect(png.status()).toBe(200);
        expect(png.headers()["content-type"]).toBe("image/png");
      }
    });
  }
  expect(errors).toEqual([]);
});

test("the sitemap lists every content page", async ({ request }) => {
  const xml = await (await request.get("/sitemap.xml")).text();
  const locs = [...xml.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]);
  expect(locs).toEqual(
    expect.arrayContaining(PAGES.map(({ path }) => `${CANONICAL}${path}`)),
  );
});

test("an unknown slug is a real 404", async ({ request }) => {
  for (const path of ["/blog/nope", "/compare/nope", "/for/nope"]) {
    expect((await request.get(path)).status(), path).toBe(404);
  }
});

test("the landing and footer link to the content pages", async ({ page }) => {
  await page.goto("/");
  await page
    .getByRole("navigation", { name: "Main navigation" })
    .getByRole("link", { name: "Blog" })
    .click();
  await expect(page).toHaveURL(/\/blog$/);

  const footer = page.getByRole("navigation", { name: "Footer navigation" });
  await footer.getByRole("link", { name: "Showbug vs Jam" }).click();
  await expect(page).toHaveURL(/\/compare\/jam$/);
  await expect(
    page.getByRole("heading", { level: 1, name: "Showbug vs Jam" }),
  ).toBeVisible();
  await expect(page.getByText(/Last checked/).first()).toBeVisible();

  await footer.getByRole("link", { name: "Agencies" }).click();
  await expect(page).toHaveURL(/\/for\/agencies$/);
});

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme} theme`, () => {
    test.use({ colorScheme: scheme });
    test("content pages pass axe", async ({ page }) => {
      for (const path of [
        "/blog",
        "/blog/customer-bug-reports-to-linear",
        "/compare",
        "/compare/marker-io",
        "/for/b2b-customer-success",
      ]) {
        await page.goto(path);
        await expectAccessible(page, `${path} (${scheme})`);
      }
    });
  });
}

test("the hero's buttons keep their labels on one line, from a small laptop to a desktop", async ({
  page,
}) => {
  for (const path of ["/", "/for/saas-product-teams"])
    for (const width of [390, 1024, 1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(path);
      const main = page.locator("main").first();
      for (const name of ["Join the waitlist", "See an example report"]) {
        const button = main.getByRole("link", { name }).first();
        await expect(button).toBeVisible();
        // One line of text: a wrapped label made a two-line button beside one-line ones.
        const lines = await button.evaluate((el) => {
          const style = getComputedStyle(el);
          const content =
            el.clientHeight -
            parseFloat(style.paddingTop) -
            parseFloat(style.paddingBottom);
          return Math.round(content / parseFloat(style.lineHeight));
        });
        expect(lines, `${name} on ${path} at ${width} px`).toBeLessThanOrEqual(
          1,
        );
        // And it is inside the window.
        const box = (await button.boundingBox())!;
        expect(box.x + box.width, `${name} at ${width} px`).toBeLessThanOrEqual(
          width,
        );
      }
    }
});
