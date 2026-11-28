import type { Page } from "@playwright/test";
import { addMember, call, createProject, rand } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";

/** A card of the page, found by its heading (a section has no landmark name of its own). */
const section = (page: Page, title: string) =>
  page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: title, exact: true }) });

test.describe("settings", () => {
  test("the audit log says who changed what @local", async ({ owner }) => {
    const { page, org, user } = owner;
    await createProject(user.token, org.id, "Shop", ["https://shop.test"]);
    await page.goto(`${owner.dash}/settings`);

    await act.fill(page.getByLabel("Organisation name"), `${org.name}-renamed`);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    // The toast, not the audit log's row for the same event (which reads the same once the log has refreshed).
    await expect(
      page.locator("[data-sonner-toast]").filter({
        hasText: "Organisation renamed",
      }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", {
        name: `Organisation: ${org.name}-renamed. Switch organisation`,
      }),
    ).toBeVisible();

    await page.reload();
    const log = section(page, "Audit log");
    const rows = log.getByRole("row");
    await expect(rows.nth(1)).toContainText("org.renamed"); // newest first
    await expect(
      log.getByRole("row", { name: /project\.created/ }),
    ).toContainText("QA owner");
    await expect(log.getByRole("row", { name: /org\.created/ })).toContainText(
      "QA owner",
    );
  });

  test("the last owner cannot leave @local", async ({ owner }) => {
    const { page, org } = owner;
    await page.goto(`${owner.dash}/settings`);
    await act.click(page.getByRole("button", { name: "Leave organisation" }));
    const dialog = page.getByRole("dialog", { name: `Leave ${org.name}?` });
    await dialog.getByRole("button", { name: "Leave", exact: true }).click();

    await expect(
      page.getByText("An organisation needs at least one owner."),
    ).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`/dashboard/${org.id}/settings$`));
  });

  test("a member sees the settings but cannot change them @local", async ({
    owner,
    as,
  }) => {
    const member = await addMember(owner.user, owner.org.id, "member");
    const theirs = await as(member);
    await theirs.goto(`${owner.dash}/settings`);

    await expect(
      theirs.getByRole("heading", { level: 1, name: "Settings" }),
    ).toBeVisible();
    await expect(theirs.getByLabel("Organisation name")).toBeDisabled();
    await expect(
      theirs.getByRole("button", { name: "Save", exact: true }),
    ).toHaveCount(0);
    await expect(
      theirs.getByRole("heading", { name: "Audit log" }),
    ).toHaveCount(0);

    await theirs.goto(`${owner.dash}/settings/tokens`);
    await expect(
      theirs.getByRole("heading", {
        name: "Only owners and admins can manage API tokens",
      }),
    ).toBeVisible();
  });
});

test.describe("API tokens", () => {
  test("create one, see it once, use it, revoke it", async ({ owner }) => {
    const { page } = owner;
    const name = `qa-ci-${rand()}`;
    await page.goto(`${owner.dash}/settings`); // reached from Settings, as a person would
    await act.click(page.getByRole("link", { name: "Manage tokens" }));
    await expect(page).toHaveURL(`${owner.dash}/settings/tokens`);
    await expect(
      page.getByRole("heading", { level: 1, name: "API tokens" }),
    ).toBeVisible();

    await act.fill(page.getByLabel("Name", { exact: true }), name);
    await page
      .getByRole("combobox", { name: "Expires after" })
      .selectOption("7");
    await page.getByRole("button", { name: "Read-only" }).click();
    await expect(
      page.getByRole("checkbox", { name: "org:read" }),
    ).toBeChecked();
    await expect(
      page.getByRole("checkbox", { name: "projects:write" }),
    ).not.toBeChecked();
    await page.getByRole("button", { name: "Create token" }).click();

    const panel = page.getByRole("region", { name: `Token “${name}” created` });
    await expect(panel).toContainText("Shown once");
    const token = (await panel.locator("code").first().textContent())!;
    expect(token).toMatch(/^sbp_/);
    await panel.getByRole("button", { name: "Copy token" }).click();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
      token,
    );

    // It is a working credential, with the permissions that were ticked.
    const me = await call("/me", { token });
    expect(me.token.name).toBe(name);
    expect(me.token.scopes).toContain("org:read");
    expect(me.token.scopes).not.toContain("projects:write");

    await panel.getByRole("button", { name: "Done" }).click();
    await expect(panel).toBeHidden();
    await page.reload();
    await expect(page.getByText(token)).toHaveCount(0); // never shown again

    const row = page.getByRole("row", { name: new RegExp(name) });
    await expect(row).toContainText("Active");
    await expect(row).toContainText(`sbp_…${token.slice(-4)}`);
    await expect(row.getByRole("list", { name: "Permissions" })).toContainText(
      "org:read",
    );

    await act.click(row.getByRole("button", { name: "Revoke" }));
    const dialog = page.getByRole("dialog", { name: `Revoke “${name}”?` });
    await dialog.getByRole("button", { name: "Revoke token" }).click();
    await expect(page.getByText("Token revoked")).toBeVisible();
    await expect(row).toContainText("Revoked");
    await expect(row.getByRole("button", { name: "Revoke" })).toBeHidden();
    await expect(call("/me", { token })).rejects.toMatchObject({ status: 401 });
  });

  test("a token needs a name @local", async ({ owner }) => {
    const { page } = owner;
    await page.goto(`${owner.dash}/settings/tokens`);
    await expect(page.getByText("No tokens yet")).toBeVisible();
    await act.click(page.getByRole("button", { name: "Create token" }));
    await expect(page.getByLabel("Name", { exact: true })).toHaveJSProperty(
      "validity.valueMissing",
      true,
    );
    await expect(page.getByText("No tokens yet")).toBeVisible();
  });
});
