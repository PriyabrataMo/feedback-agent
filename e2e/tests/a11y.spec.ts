import type { Locator, Page } from "@playwright/test";
import { createProject, rand, record } from "../support/api";
import { act } from "../support/act";
import { expectAccessible } from "../support/axe";
import { DEMO } from "../support/env";
import { expect, test, type Owner } from "../support/fixtures";
import { replay } from "../support/rrweb";

// WCAG 2.2 AA: axe on the main pages, and the fixes of .audit/a11y-report.md that axe cannot see.

const ORIGIN = "https://shop.test";

/** A project with one ended session that has a replay, a transcript, a console error and a failed request. */
async function seed(owner: Owner) {
  const project = await createProject(
    owner.user.token,
    owner.org.id,
    `qa-shop-${rand()}`,
    [ORIGIN],
  );
  const t0 = Date.now();
  const session = await record(project, {
    url: `${ORIGIN}/checkout`,
    userId: "dana",
    events: replay(t0),
    transcript: [
      { role: "agent", text: "What problem are you running into?", at: 300 },
      { role: "user", text: "The pay button fails", at: 1200 },
    ],
    context: {
      consoleLogs: [
        {
          level: "error",
          message: "TypeError: total is undefined",
          at: t0 + 900,
        },
      ],
      networkRequests: [
        {
          type: "fetch",
          method: "POST",
          url: `${ORIGIN}/api/pay`,
          status: 500,
          durationMs: 12,
          at: t0 + 1000,
        },
      ],
    },
  });
  return { project, session };
}

/** Presses Tab until `target` has the focus (a real keyboard walk, so :focus-visible applies). */
async function tabTo(page: Page, target: Locator, max = 60) {
  for (let i = 0; i < max; i++) {
    await page.keyboard.press("Tab");
    if (await target.evaluate((el) => el === document.activeElement)) return;
  }
  throw new Error("Tab never reached the target");
}

for (const scheme of ["light", "dark"] as const) {
  test.describe(`axe finds nothing serious, ${scheme} theme`, () => {
    test.use({ colorScheme: scheme });

    test("on the public pages", async ({ page }) => {
      for (const [path, heading] of [
        ["/login", "Sign in to Showbug"],
        ["/", null],
        ["/docs", null],
      ] as const) {
        await page.goto(path);
        await expect(
          heading
            ? page.getByRole("heading", { level: 1, name: heading })
            : page.getByRole("heading", { level: 1 }),
        ).toBeVisible();
        await page.waitForLoadState("networkidle");
        await expectAccessible(page, path);
      }
    });

    test("on the dashboard pages", async ({ owner }) => {
      const { page, dash } = owner;
      const { project, session } = await seed(owner);
      for (const [path, heading] of [
        [dash, "Projects"],
        [`${dash}/sessions`, "Sessions"],
        [`${dash}/sessions/${session}`, null],
        [`${dash}/projects/${project.id}`, project.name],
        [`${dash}/projects/${project.id}/integrations`, null],
        [`${dash}/settings/integrations`, null],
        [`${dash}/members`, "Members"],
        [`${dash}/settings`, "Settings"],
        [`${dash}/settings/tokens`, "API tokens"],
      ] as const) {
        await page.goto(path);
        await expect(
          heading
            ? page.getByRole("heading", { level: 1, name: heading })
            : page.getByRole("heading", { level: 1 }),
        ).toBeVisible();
        await page.waitForLoadState("networkidle");
        await expectAccessible(page, path);
      }

      // The session's other lists, and a dialog open.
      await page.goto(`${dash}/sessions/${session}`);
      await page.getByRole("tab", { name: /^Network/ }).click();
      await expect(page.getByRole("list", { name: "Network" })).toBeVisible();
      await expectAccessible(page, "the session's network list");
      await page.goto(dash);
      await act.click(
        page.getByRole("button", { name: "New project" }).first(),
      );
      await expect(
        page.getByRole("dialog", { name: "New project" }),
      ).toBeVisible();
      await expectAccessible(page, "the New project dialog");
    });
  });
}

test("a project card shows where the keyboard is", async ({ owner }) => {
  const { page } = owner;
  const { project } = await seed(owner);
  await page.goto(owner.dash);
  // The card's own link (the setup checklist also links the project by name).
  const link = page
    .getByRole("article")
    .getByRole("link", { name: project.name });
  // The ring is the link's own ::after, which covers the card; it shows as soon as the link has the focus.
  const ring = () =>
    link.evaluate((el) => getComputedStyle(el, "::after").boxShadow);
  await expect(link).toBeVisible();
  expect(await ring()).toBe("none");
  await tabTo(page, link);
  expect(await ring()).toMatch(/0px 0px 0px 2px/);
});

test("a refused New project keeps what was typed and takes the keyboard to the bad field", async ({
  owner,
}) => {
  const { page } = owner;
  await page.goto(owner.dash);
  await act.click(page.getByRole("button", { name: "New project" }).first());
  const dialog = page.getByRole("dialog", { name: "New project" });
  const name = dialog.getByLabel("Name");
  const origins = dialog.getByLabel("Allowed origins");
  await name.fill("qa-bad-origin");
  await origins.fill("ftp://shop.test"); // not http(s): the API refuses it
  await dialog.getByRole("button", { name: "Create project" }).click();

  await expect(origins).toBeFocused();
  await expect(origins).toHaveAttribute("aria-invalid", "true");
  const describedBy = (await origins.getAttribute("aria-describedby"))!;
  await expect(page.locator(`[id="${describedBy}"]`)).toHaveRole("alert");
  await expect(name).toHaveValue("qa-bad-origin");
  await expect(origins).toHaveValue("ftp://shop.test");
});

test.describe("a failed form takes the keyboard to its error", () => {
  test.skip(!DEMO.email, "needs the demo sign-in");

  test("sign-in", async ({ page }) => {
    await page.goto("/login");
    await act.fill(page.locator("#demo-email"), DEMO.email);
    const password = page.locator("#demo-password");
    await password.fill(`${DEMO.password}-not`);
    // From the button, which is disabled while the request runs: the focus must not drop to the page.
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await expect(
      page.getByText("That email or password is not right."),
    ).toBeVisible();
    await expect(password).toBeFocused();
    await expect(password).toHaveAttribute("aria-invalid", "true");
    await expect(password).toHaveAccessibleDescription(
      "That email or password is not right.",
    );
  });
});

test("an invite to someone already in the organisation points at the email", async ({
  owner,
}) => {
  const { page, user } = owner;
  await page.goto(`${owner.dash}/members`);
  const email = page.getByLabel("Email");
  await act.fill(email, user.email);
  await page.getByRole("button", { name: "Send invite" }).click();
  await expect(email).toHaveAttribute("aria-invalid", "true");
  await expect(email).toBeFocused();
  await expect(email).toHaveAccessibleDescription(/.+/);
});

test("a token with no permission ticked points at the permissions", async ({
  owner,
}) => {
  const { page } = owner;
  await page.goto(`${owner.dash}/settings/tokens`);
  await act.fill(page.getByLabel("Name"), "qa-no-scopes");
  await page.getByRole("button", { name: "Create token" }).click();
  const permissions = page.getByRole("group", { name: "Permissions" });
  await expect(permissions).toHaveAccessibleDescription(
    /Choose at least one permission\./,
  );
  await expect(permissions.getByRole("checkbox").first()).toBeFocused();
});

test("the organisation switcher is named by what it shows", async ({
  owner,
}) => {
  const { page, org } = owner;
  await page.goto(owner.dash);
  const switcher = page.getByRole("button", { name: `${org.name} owner` });
  await expect(switcher).toBeVisible();
  await expect(switcher).toHaveAccessibleDescription("Switch organisation");
});

test("the audit log scrolls by keyboard on a narrow screen", async ({
  owner,
}) => {
  const { page } = owner;
  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto(`${owner.dash}/settings`);
  const log = page.getByRole("region", { name: "Audit log" });
  await tabTo(page, log);
  await expect(log).toBeFocused();
});

test("the number of sessions is said after a filter changes", async ({
  owner,
}) => {
  const { page } = owner;
  await seed(owner);
  await page.goto(`${owner.dash}/sessions`);
  const count = page.getByRole("status").filter({ hasText: /session/ });
  await expect(count).toHaveText("1 session");
  await count.evaluate((el) => el.setAttribute("data-kept", ""));
  await act.select(page.getByLabel("Status"), { label: "Abandoned" });
  await expect(count).toHaveText("No sessions match these filters");
  await expect(count).toHaveAttribute("data-kept", ""); // the same live region, not a new one
});

test("Tab and Shift+Tab stay on the controls of an open dialog", async ({
  owner,
}) => {
  const { page } = owner;
  await page.goto(owner.dash);
  await act.click(page.getByRole("button", { name: "New project" }).first());
  const dialog = page.getByRole("dialog", { name: "New project" });
  await expect(dialog.getByLabel("Name")).toBeFocused();
  const where = () =>
    page.evaluate(() => {
      const el = document.activeElement;
      const popup = document.querySelector('[role="dialog"]');
      if (!el || el === document.body) return "body";
      if (el.hasAttribute("data-base-ui-focus-guard")) return "guard";
      return popup?.contains(el) ? "dialog" : "outside";
    });
  for (const key of ["Tab", "Shift+Tab"]) {
    for (let i = 0; i < 8; i++) {
      await page.keyboard.press(key);
      expect(await where(), `${key} #${i + 1}`).toBe("dialog");
    }
  }
});

test("the replay slider is at least 24 px tall", async ({ owner }) => {
  const { page } = owner;
  const { session } = await seed(owner);
  await page.goto(`${owner.dash}/sessions/${session}`);
  const slider = page.getByRole("slider", { name: "Replay position" });
  await expect(slider).toBeVisible();
  expect((await slider.boundingBox())!.height).toBeGreaterThanOrEqual(24);
});

test("the search box has the border of the other fields", async ({ owner }) => {
  const { page } = owner;
  await page.goto(`${owner.dash}/sessions`);
  const border = (target: Locator) =>
    target.evaluate((el) => getComputedStyle(el).borderTopColor);
  const select = page.getByLabel("Status");
  await expect(select).toBeVisible();
  expect(
    await border(page.getByRole("searchbox", { name: "Search sessions" })),
  ).toBe(await border(select));
});

test("the single-key shortcuts (/ among them) can be turned off and on again", async ({
  owner,
}) => {
  const { page } = owner;
  await page.goto(`${owner.dash}/sessions`);
  const search = page.getByRole("searchbox", { name: "Search sessions" });
  const menu = page.getByRole("button", { name: /account menu for/i });
  const away = () => page.locator("main").click({ position: { x: 4, y: 4 } });
  await expect(search).toHaveAttribute("aria-keyshortcuts", "/");

  await act.click(menu);
  await page
    .getByRole("menuitem", { name: "Turn off single-key shortcuts" })
    .click();
  await away();
  await page.keyboard.press("/");
  await expect(search).not.toBeFocused();
  await expect(search).not.toHaveAttribute("aria-keyshortcuts", /./);
  await page.keyboard.press("?"); // the help sheet is a single-key shortcut too
  await expect(page.getByRole("dialog")).toHaveCount(0);

  await page.reload(); // the choice is kept
  await act.click(menu);
  await page
    .getByRole("menuitem", { name: "Turn on single-key shortcuts" })
    .click();
  await away();
  await page.keyboard.press("/");
  await expect(search).toBeFocused();
});
