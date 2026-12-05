import fs from "node:fs";
import path from "node:path";
import type { Page } from "@playwright/test";
import { addMember, call, createProject, type Org } from "../support/api";
import { act } from "../support/act";
import { expectAccessible } from "../support/axe";
import { expect, test } from "../support/fixtures";

// The Usage page (docs/usage.md): the plan, this month's meters with their 80% and 100% states, each project, six
// months of trend, CSV export, the dashboard banner, and owners and admins only. The usage is seeded as the API's
// rollup (support/db.ts): recording 128 reports through the widget would take the run's whole budget.

const period = (monthsAgo: number) => {
  const now = new Date();
  const d = new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - monthsAgo, 1),
  );
  return d.toISOString().slice(0, 7);
};
const monthName = (p: string) =>
  new Date(`${p}-01T00:00:00Z`).toLocaleDateString("en-US", {
    timeZone: "UTC",
    month: "long",
    year: "numeric",
  });

/** Screenshots for the change's write-up, only when asked for (USAGE_SHOTS=<dir>): the page at `y`, a viewport tall. */
async function shot(page: Page, name: string, y = 0) {
  const dir = process.env.USAGE_SHOTS;
  if (!dir) return;
  fs.mkdirSync(dir, { recursive: true });
  await page.evaluate((top) => window.scrollTo(0, top), y);
  await page.screenshot({ path: path.join(dir, `${name}.png`) });
}

const section = (page: Page, title: string) =>
  page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: title, exact: true }) });

async function seed(
  db: import("../support/db").TestDb,
  token: string,
  org: Org,
) {
  const project = await createProject(token, org.id, "Checkout web", [
    "https://shop.example",
  ]);
  const months = [5, 4, 3, 2, 1, 0].map((ago, i) => ({
    period: period(ago),
    reports: ago === 0 ? 128 : 40 + i * 15,
    sessions: ago === 0 ? 141 : 50 + i * 15,
    voiceSeconds: ago === 0 ? 128 * 150 : (40 + i * 15) * 140,
    storageBytes: ago === 0 ? 640 * 1024 ** 2 : 200 * 1024 ** 2,
    deliveries: ago === 0 ? 120 : 30,
    projectId: project.id,
  }));
  await db.seedUsage(org.id, "team", months);
  return project;
}

for (const scheme of ["light", "dark"] as const) {
  test.describe(`usage, ${scheme}`, () => {
    test.use({ colorScheme: scheme, viewport: { width: 1280, height: 900 } });

    test(`an owner sees the 85% banner, the plan, the meters, each project and the trend, and exports CSV @local`, async ({
      owner,
      db,
    }) => {
      const { page, org, user } = owner;
      await seed(db, user.token, org);

      await page.goto(owner.dash);
      const banner = page
        .getByRole("status")
        .filter({ hasText: "of the reports in your plan" });
      await expect(banner).toHaveText(
        /You've used 85% of the reports in your plan this month\./,
      );
      await shot(page, `dashboard-banner-${scheme}`);
      await act.click(banner.getByRole("link", { name: "See usage" }));

      await expect(page).toHaveURL(/\/settings\/usage$/);
      await expect(
        page.getByRole("heading", { name: "Usage", level: 1 }),
      ).toBeVisible();
      await expect(section(page, "Team plan")).toContainText("150");
      await expect(section(page, "Team plan")).toContainText(
        monthName(period(0)),
      );
      const reports = page.getByRole("meter", { name: "Reports" });
      await expect(reports).toHaveAttribute(
        "aria-valuetext",
        "Reports: 128 of 150 used (85%), nearing the plan figure",
      );
      await expect(
        page.getByRole("meter", { name: "Projects" }),
      ).toHaveAttribute("aria-valuetext", "Projects: 1 of 3 used (33%)");
      await expect(section(page, "This period")).toContainText("320 min");
      await expect(section(page, "This period")).toContainText("640 MB");
      const row = page.getByRole("row").filter({ hasText: "Checkout web" });
      await expect(row.getByRole("cell").nth(1)).toHaveText("128");
      await page.getByText("Show as a table").click();
      await expect(
        section(page, "Last six months").getByRole("row"),
      ).toHaveCount(7);
      await expectAccessible(page, `usage page, ${scheme}`);
      await shot(page, `usage-${scheme}`);
      await shot(page, `usage-${scheme}-lower`, 1000);

      const download = page.waitForEvent("download");
      await page.getByRole("button", { name: "Export CSV" }).click();
      const file = await download;
      expect(file.suggestedFilename()).toBe(`showbug-usage-${period(0)}.csv`);
      const csv = fs
        .readFileSync((await file.path())!, "utf8")
        .trim()
        .split("\n");
      expect(csv[0]).toBe(
        "period,project_id,project,reports,sessions,voice_minutes,storage_mb,deliveries",
      );
      expect(csv.at(-1)).toBe(`${period(0)},,Total,128,141,320,640,120`);

      // Last month: its own figures, and no banner (the banner is about this month only).
      await act.select(page.getByLabel("Month", { exact: true }), period(1));
      await expect(page).toHaveURL(new RegExp(`period=${period(1)}`));
      await expect(reports).toHaveAttribute(
        "aria-valuetext",
        "Reports: 100 of 150 used (66%)",
      );
      await expect(
        page.getByRole("status").filter({ hasText: "reports in your plan" }),
      ).toHaveCount(0);

      // At 1024 px nothing runs past the page's edge.
      await page.setViewportSize({ width: 1024, height: 800 });
      expect(
        await page.evaluate(
          () =>
            document.documentElement.scrollWidth <=
            document.documentElement.clientWidth,
        ),
      ).toBe(true);
    });
  });
}

test("a member sees neither the page's figures nor the banner, and the API refuses them @local", async ({
  owner,
  as,
  db,
}) => {
  const { org, user } = owner;
  await seed(db, user.token, org);
  const member = await addMember(user, org.id, "member");
  const page = await as(member);
  await page.goto(`/dashboard/${org.id}/settings/usage`);
  await expect(
    page.getByRole("heading", { name: "Only owners and admins see usage" }),
  ).toBeVisible();
  await expect(page.getByRole("meter")).toHaveCount(0);
  await page.goto(`/dashboard/${org.id}`);
  await expect(
    page.getByRole("heading", { name: "Projects", level: 1 }),
  ).toBeVisible();
  await expect(page.getByText("of the reports in your plan")).toHaveCount(0);
  await expect(
    call(`/orgs/${org.id}/usage`, { token: member.token }),
  ).rejects.toMatchObject({ status: 403 });
});
