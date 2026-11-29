import type { Page } from "@playwright/test";
import { addMember, call, createOrg, rand, type Org } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";

// How long an organisation keeps its sessions, and deleting an organisation (owner only, with a grace period).
// The e2e API runs with LIFECYCLE=off (playwright.config.ts), so a deletion stays in its grace period: nothing is
// ever purged under these tests. They make accounts and organisations of their own, so they need a disposable stack.

/** A card of the page, found by its heading (a section has no landmark name of its own). */
const section = (page: Page, title: string) =>
  page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: title, exact: true }) });

/** The toast, not the audit log's row for the same change. */
const toast = (page: Page, text: string) =>
  page.locator("[data-sonner-toast]").filter({ hasText: text });

const retention = (token: string, org: Org) =>
  call(`/orgs/${org.id}/retention`, { token });

const CHOICES = [
  "10 days",
  "15 days",
  "30 days",
  "45 days",
  "60 days",
  "90 days",
];

test.describe("data retention", () => {
  test("an owner picks one of six periods, confirms before lowering it, and every change is audited @local", async ({
    owner,
  }) => {
    const { page, org, user } = owner;
    await page.goto(`${owner.dash}/settings`);
    const card = section(page, "Data retention");
    const days = card.getByLabel("Keep sessions for");
    const update = card.getByRole("button", { name: "Update retention" });
    await expect(days).toHaveValue("90");
    await expect(days.locator("option")).toHaveText(CHOICES);
    await expect(update).toBeDisabled(); // nothing to change yet
    await expect(
      card.getByRole("link", { name: "Contact us" }),
    ).toHaveAttribute("href", "mailto:support@showbugai.com");
    await expect(card).toContainText("Need longer? Contact us");

    // Lowering it deletes reports: it asks first, and Cancel changes nothing.
    await act.select(days, "30");
    await act.click(update);
    const dialog = page.getByRole("dialog", {
      name: "Keep sessions for 30 days?",
    });
    await expect(dialog).toContainText(
      "Reports older than 30 days will be deleted within a day. This can't be undone.",
    );
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
    expect(await retention(user.token, org)).toMatchObject({
      retentionDays: 90,
    });

    await act.click(update);
    await dialog.getByRole("button", { name: "Lower retention" }).click();
    await expect(toast(page, "Retention updated")).toBeVisible();
    await expect(dialog).toBeHidden();
    expect(await retention(user.token, org)).toMatchObject({
      retentionDays: 30,
      custom: false,
    });

    // Raising it deletes nothing, so it does not ask.
    await act.select(days, "60");
    await act.click(update);
    await expect(toast(page, "Retention updated").last()).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect
      .poll(async () => (await retention(user.token, org)).retentionDays)
      .toBe(60);

    // It is kept, and the audit log says who changed it, once per change.
    await page.reload();
    await expect(days).toHaveValue("60");
    const log = section(page, "Audit log");
    const rows = log.getByRole("row", { name: /org\.retention_changed/ });
    await expect(rows).toHaveCount(2);
    await expect(rows.first()).toContainText("QA owner");
  });

  test("the API takes only the six periods, from an owner, and nothing changes otherwise @local", async ({
    owner,
  }) => {
    const { org, user } = owner;
    const put = (token: string, days: unknown) =>
      call(`/orgs/${org.id}/retention`, {
        token,
        method: "PUT",
        body: { days },
      });
    for (const days of [7, 20, 120, 365, null, "30"]) {
      await expect(put(user.token, days)).rejects.toMatchObject({
        status: 422,
        body: { error: { code: "invalid_retention" } },
      });
    }
    const admin = await addMember(user, org.id, "admin");
    await expect(put(admin.token, 30)).rejects.toMatchObject({ status: 403 });
    expect(await retention(user.token, org)).toMatchObject({
      retentionDays: 90,
      custom: false,
    });
  });

  test("a longer retention an operator set shows as custom, and the owner can only go back to one of the six @local", async ({
    owner,
    db,
  }) => {
    const { page, org, user } = owner;
    await db.setRetention(org.id, 180);
    await page.goto(`${owner.dash}/settings`);
    const card = section(page, "Data retention");
    const days = card.getByLabel("Keep sessions for");
    const update = card.getByRole("button", { name: "Update retention" });
    await expect(card.getByTestId("retention-current")).toHaveText(
      "Custom: 180 days, set by Showbug",
    );
    // Nothing is chosen, and 180 is not one of the options: the owner cannot set it again.
    await expect(days).toHaveValue("");
    await expect(days.locator("option:not([disabled])")).toHaveText(CHOICES);
    await expect(update).toBeDisabled();

    // Every choice is shorter than 180 days, so going back asks first.
    await act.select(days, "90");
    await act.click(update);
    const dialog = page.getByRole("dialog", {
      name: "Keep sessions for 90 days?",
    });
    await expect(dialog).toContainText(
      "Reports older than 90 days will be deleted within a day. This can't be undone.",
    );
    await dialog.getByRole("button", { name: "Lower retention" }).click();
    await expect(toast(page, "Retention updated")).toBeVisible();
    await expect(card.getByTestId("retention-current")).toHaveCount(0);
    await expect(days).toHaveValue("90");
    expect(await retention(user.token, org)).toMatchObject({
      retentionDays: 90,
      custom: false,
    });
  });

  test("admins see the retention read-only, viewers and members not at all @local", async ({
    owner,
    as,
    db,
  }) => {
    for (const role of ["viewer", "member"] as const) {
      const theirs = await as(await addMember(owner.user, owner.org.id, role));
      await theirs.goto(`${owner.dash}/settings`);
      await expect(
        theirs.getByRole("heading", { level: 1, name: "Settings" }),
      ).toBeVisible();
      await expect(
        theirs.getByRole("heading", { name: "Data retention" }),
      ).toHaveCount(0);
    }

    const admin = await as(await addMember(owner.user, owner.org.id, "admin"));
    await admin.goto(`${owner.dash}/settings`);
    const card = section(admin, "Data retention");
    await expect(card.getByTestId("retention-current")).toHaveText("90 days");
    await expect(card).toContainText("Only an owner can change it.");
    await expect(card.getByLabel("Keep sessions for")).toHaveCount(0);
    await expect(
      card.getByRole("button", { name: "Update retention" }),
    ).toHaveCount(0);

    await db.setRetention(owner.org.id, 365);
    await admin.reload();
    await expect(card.getByTestId("retention-current")).toHaveText(
      "Custom: 365 days, set by Showbug",
    );
  });
});

test.describe("deleting an organisation", () => {
  /** Opens the dialog, and returns what it holds. The page behind a modal is hidden from roles, so read it first. */
  async function openDialog(page: Page, org: Org) {
    await act.click(
      section(page, "Delete organisation").getByRole("button", {
        name: "Delete organisation…",
      }),
    );
    const dialog = page.getByRole("dialog", { name: `Delete ${org.name}?` });
    return {
      dialog,
      confirm: dialog.getByRole("button", {
        name: "Delete organisation",
        exact: true,
      }),
    };
  }

  const slugOf = async (token: string, org: Org): Promise<string> =>
    (await call(`/orgs/${org.id}`, { token })).slug;

  test("only an owner sees it, the slug must be typed, and it starts a grace period @local", async ({
    owner,
    as,
  }) => {
    const { page, org, user } = owner;
    const slug = await slugOf(user.token, org);
    const adminUser = await addMember(user, org.id, "admin");
    const admin = await as(adminUser);
    await admin.goto(`${owner.dash}/settings`);
    await expect(
      admin.getByRole("heading", { level: 1, name: "Settings" }),
    ).toBeVisible();
    // An admin may see the retention, not delete the organisation.
    await expect(
      admin.getByRole("heading", { name: "Data retention" }),
    ).toBeVisible();
    await expect(
      admin.getByRole("heading", { name: "Delete organisation", exact: true }),
    ).toHaveCount(0);

    await page.goto(`${owner.dash}/settings`);
    // The page says what it does, for how long it can be undone, and how.
    const zone = section(page, "Delete organisation");
    await expect(zone).toContainText("erases it for good after 7 days");
    await expect(zone).toContainText("Contact support within the 7 days");
    await expect(zone).toContainText(org.id);
    const { dialog, confirm } = await openDialog(page, org);
    await expect(dialog).toContainText("In 7 days everything in it is erased");
    await expect(confirm).toBeDisabled();

    const typed = dialog.getByLabel(`Type ${slug} to confirm`);
    for (const wrong of [slug.slice(0, -1), slug.toUpperCase(), `${slug} `]) {
      await typed.fill(wrong);
      await expect(confirm).toBeDisabled();
    }
    await typed.fill(slug);
    await expect(confirm).toBeEnabled();
    await confirm.click();

    await expect(page).toHaveURL(/\/dashboard\/deleted\?/);
    await expect(
      page.getByRole("heading", {
        name: "Organisation scheduled for deletion",
      }),
    ).toBeVisible();
    // It says when, and which organisation to name to support.
    // The page it left stays in the DOM, hidden (Next keeps previous routes): look only at what is shown.
    const until = await page
      .locator("time:visible")
      .first()
      .getAttribute("datetime");
    const daysLeft = (Date.parse(until ?? "") - Date.now()) / 86_400_000;
    expect(daysLeft).toBeGreaterThan(6.9);
    expect(daysLeft).toBeLessThan(7.1);
    await expect(
      page.locator("code:visible").filter({ hasText: org.id }),
    ).toHaveCount(1);
    await expect(page.getByText("contact support before then")).toBeVisible();

    // Hidden for everyone at once, members and the owner alike, and gone from the owner's list.
    for (const token of [user.token, adminUser.token]) {
      await expect(call(`/orgs/${org.id}`, { token })).rejects.toMatchObject({
        status: 404,
      });
    }
    const me = await call("/me", { token: user.token });
    expect(me.orgs.map((o: Org) => o.id)).not.toContain(org.id);

    // The account has no organisation left: it is offered a new one.
    await page.getByRole("link", { name: "Back to the dashboard" }).click();
    await expect(page).toHaveURL(/\/onboarding/);
    await expect(
      page.getByRole("heading", { name: "Create your organisation" }),
    ).toBeVisible();
  });

  test("cancelling the dialog deletes nothing and forgets what was typed @local", async ({
    owner,
  }) => {
    const { page, org, user } = owner;
    const slug = await slugOf(user.token, org);
    await page.goto(`${owner.dash}/settings`);
    const first = await openDialog(page, org);
    await first.dialog.getByLabel(`Type ${slug} to confirm`).fill(slug);
    await expect(first.confirm).toBeEnabled();
    await first.dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(first.dialog).toBeHidden();

    const second = await openDialog(page, org);
    await expect(
      second.dialog.getByLabel(`Type ${slug} to confirm`),
    ).toHaveValue("");
    await expect(second.confirm).toBeDisabled();
    expect(await slugOf(user.token, org)).toBe(slug); // still there, and still reachable
    await expect(page).toHaveURL(`${owner.dash}/settings`);
  });

  test("an account's other organisations stay, and the dashboard opens the next one @local", async ({
    owner,
  }) => {
    const { page, org, user } = owner;
    const keep = await createOrg(user.token, `qa-e2e-keep-${rand()}`);
    const slug = await slugOf(user.token, org);
    await page.goto(`${owner.dash}/settings`);
    const { dialog, confirm } = await openDialog(page, org);
    await act.fill(dialog.getByLabel(`Type ${slug} to confirm`), slug);
    await confirm.click();
    await expect(page).toHaveURL(/\/dashboard\/deleted\?/);

    await page.getByRole("link", { name: "Back to the dashboard" }).click();
    await expect(page).toHaveURL(`/dashboard/${keep.id}`);
    const me = await call("/me", { token: user.token });
    expect(me.orgs.map((o: Org) => o.id)).toEqual([keep.id]);
    expect((await call(`/orgs/${keep.id}`, { token: user.token })).name).toBe(
      keep.name,
    );
  });
});
