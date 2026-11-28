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
