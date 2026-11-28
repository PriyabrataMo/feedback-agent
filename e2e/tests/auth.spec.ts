import { createOrg } from "../support/api";
import { act } from "../support/act";
import { DEMO } from "../support/env";
import { expect, test } from "../support/fixtures";

test.describe("sign-in", () => {
  test.skip(
    !DEMO.email,
    "set E2E_DEMO_EMAIL and E2E_DEMO_PASSWORD to sign in with the demo form",
  );

  test("demo sign-in opens the dashboard, and sign-out closes it", async ({
    page,
  }) => {
    await page.goto("/login");
    await act.fill(page.locator("#demo-email"), DEMO.email);
    await page.locator("#demo-password").fill(DEMO.password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();

    // A first sign-in has no organisation yet and is asked to make one; a later one lands in its dashboard.
    await page.waitForURL(/\/(onboarding|dashboard\/org_[\w-]+)$/);
    if (page.url().endsWith("/onboarding")) {
      await act.fill(page.getByLabel("Organisation name"), "QA demo org");
      await page.getByRole("button", { name: "Create organisation" }).click();
    }
    await expect(page).toHaveURL(/\/dashboard\/org_[\w-]+$/);
    await expect(
      page.getByRole("heading", { level: 1, name: "Projects" }),
    ).toBeVisible();

    await act.click(page.getByRole("button", { name: /^Account menu for/ }));
    await page.getByRole("menuitem", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);

    // The session is gone: a private page sends the visitor back to sign in, and remembers where they were going.
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/login\?next=%2Fdashboard$/);
  });

  test("a wrong password is refused with a reason", async ({ page }) => {
    await page.goto("/login");
    await act.fill(page.locator("#demo-email"), DEMO.email);
    await page.locator("#demo-password").fill(`${DEMO.password}-not`);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(
      page.getByText("That email or password is not right."),
    ).toBeVisible();
    await expect(page).toHaveURL(/\/login/);
  });
});

test("a private page asks a visitor to sign in first", async ({ page }) => {
  await page.goto("/dashboard/org_unknown/sessions?status=ended");
  await expect(page).toHaveURL(
    /\/login\?next=%2Fdashboard%2Forg_unknown%2Fsessions%3Fstatus%3Dended$/,
  );
  await expect(
    page.getByRole("heading", { name: "Sign in to Showbug" }),
  ).toBeVisible();
});

test("the organisation switcher moves between organisations and starts a new one @local", async ({
  owner,
}) => {
  const { page, user, org } = owner;
  const second = await createOrg(user.token, `${org.name}-second`);

  await page.goto(owner.dash);
  const switcher = (name: string) =>
    page.getByRole("button", {
      name: `Organisation: ${name}. Switch organisation`,
    });
  const item = (name: string) =>
    page.getByRole("menuitem", { name, exact: true });
  await act.click(switcher(org.name));
  await expect(item(org.name)).toBeVisible();
  await item(second.name).click();

  await expect(page).toHaveURL(`/dashboard/${second.id}`);
  await expect(switcher(second.name)).toBeVisible();
  await expect(
    page.getByRole("navigation", { name: "Breadcrumb" }),
  ).toContainText(second.name);

  await act.click(switcher(second.name));
  await item("New organisation").click();
  await expect(page).toHaveURL(/\/onboarding$/);
  await act.fill(page.getByLabel("Organisation name"), `${org.name}-third`);
  await page.getByRole("button", { name: "Create organisation" }).click();

  await expect(page).toHaveURL(/\/dashboard\/org_[\w-]+$/);
  await expect(switcher(`${org.name}-third`)).toBeVisible();
  await act.click(switcher(`${org.name}-third`));
  for (const name of [org.name, second.name, `${org.name}-third`])
    await expect(item(name)).toBeVisible();
});
