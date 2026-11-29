import { expect, test } from "../support/fixtures";

test("every page in the docs navigation loads", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto("/docs");
  const links = page
    .getByRole("navigation", { name: "Docs" })
    .getByRole("link");
  const pages = await links.evaluateAll((anchors) =>
    anchors.map((a) => ({
      title: a.textContent!.trim(),
      href: a.getAttribute("href")!,
    })),
  );
  expect(pages.length).toBeGreaterThan(10);
  expect(pages.map((p) => p.href)).toEqual(
    expect.arrayContaining(["/docs", "/docs/quick-start", "/docs/rest-api"]),
  );

  for (const { title, href } of pages) {
    await test.step(`${href} (${title})`, async () => {
      const response = await page.goto(href);
      expect(response?.status()).toBe(200);
      await expect(
        page.getByRole("main").getByRole("heading", { level: 1 }),
      ).toBeVisible();
      await expect(
        page
          .getByRole("navigation", { name: "Docs" })
          .getByRole("link", { name: title, exact: true }),
      ).toHaveAttribute("aria-current", "page");
    });
  }
  expect(errors).toEqual([]);
});

test("the docs link between each other", async ({ page }) => {
  await page.goto("/docs/quick-start");
  const nav = page.getByRole("navigation", { name: "Docs" });
  await nav.getByRole("link", { name: "Install", exact: true }).click();
  await expect(page).toHaveURL(/\/docs\/install$/);
  await expect(
    page.getByRole("main").getByRole("heading", { level: 1 }),
  ).toContainText("Install");
  await nav.getByRole("link", { name: "REST API", exact: true }).click();
  await expect(page).toHaveURL(/\/docs\/rest-api$/);
});

test("the logo takes a signed-in reader to the dashboard", async ({
  owner,
}) => {
  const { page } = owner;
  await page.goto("/docs/quick-start");
  await page.getByRole("link", { name: "Showbug home" }).click();
  await expect(page).toHaveURL(/\/dashboard\/org_[\w-]+$/);
  await expect(
    page.getByRole("heading", { level: 1, name: "Projects" }),
  ).toBeVisible();

  // And the dashboard's own Docs link comes back.
  await page.getByRole("link", { name: "Docs", exact: true }).first().click();
  await expect(page).toHaveURL(/\/docs$/);
  await page.getByRole("link", { name: "Dashboard", exact: true }).click();
  await expect(page).toHaveURL(/\/dashboard\/org_[\w-]+$/);
});

test("the logo takes a visitor who is not signed in to the sign-in page", async ({
  page,
}) => {
  await page.goto("/docs");
  await page.getByRole("link", { name: "Showbug home" }).click();
  await expect(page).toHaveURL(/\/login\?next=%2Fdashboard$/);
});

// The docs print production's addresses in every environment (apps/web/src/app/docs/_lib/origins.ts).
const API_URL = "https://api.showbugai.com";
const LOADER_ORIGIN = "https://showbugai.com";

test("the docs' code is in the page as served, with production's addresses", async ({
  browser,
}) => {
  // No script runs, as for curl or an agent reading the HTML: code that arrives only by script stays hidden.
  const context = await browser.newContext({ javaScriptEnabled: false });
  const page = await context.newPage();
  const code = page.locator("pre code");

  await page.goto("/docs/install");
  await expect(page.getByText("Loading…")).toHaveCount(0);
  await expect(code.first()).toBeVisible();
  await expect(code.first()).toContainText(
    `src="${LOADER_ORIGIN}/sdk/loader.js"`,
  );
  await expect(code.first()).toContainText(`data-api="${API_URL}"`);
  await expect(code.filter({ hasText: "connect-src" })).toContainText(API_URL);

  await page.goto("/docs/rest-api");
  await expect(code.filter({ hasText: "export API=" })).toContainText(
    `export API="${API_URL}/api/v1"`,
  );

  await page.goto("/docs/mcp");
  await expect(code.first()).toContainText(`${API_URL}/mcp`);
  // The tool table is the server's own list (apps/api/tests/test_mcp_docs.py keeps them equal).
  const main = page.getByRole("main");
  await expect(
    main.getByRole("cell", { name: "create_integration" }),
  ).toBeVisible();
  await expect(main.getByText("list_integration_options")).toHaveCount(0);
  await context.close();
});

test("the changelog lists GitHub's releases, or says where to read them", async ({
  page,
}) => {
  const response = await page.goto("/docs/changelog");
  expect(response?.status()).toBe(200);
  const main = page.getByRole("main");
  await expect(
    main.getByRole("heading", { level: 1, name: "Changelog" }),
  ).toBeVisible();
  // Read from GitHub on the server: either releases, each with its own link, or a link to the releases page.
  const releases = main.getByRole("link", { name: "On GitHub" });
  const fallback = main.getByRole("link", { name: "GitHub Releases" });
  await expect(releases.or(fallback).first()).toBeVisible();
  for (const link of await releases.all())
    await expect(link).toHaveAttribute(
      "href",
      /^https:\/\/github\.com\/PriyabrataMo\/feedback-agent\/releases\/tag\//,
    );
});
