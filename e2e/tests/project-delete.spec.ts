import type { Page } from "@playwright/test";
import {
  ApiError,
  addMember,
  call,
  createProject,
  rand,
  record,
  type Org,
  type Project,
} from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";
import { expectRows } from "../support/sessions";

// Deleting a project: owner only, the slug typed, and a grace period. The e2e API runs with LIFECYCLE=off
// (playwright.config.ts), so a deletion stays in its grace period and nothing is ever purged under these tests
// (apps/api/tests/test_project_deletion.py covers the purge). They make accounts of their own, so they need a
// disposable stack.

const ORIGIN = "https://shop.test";

/** A card of the page, found by its heading (a section has no landmark name of its own). */
const section = (page: Page, title: string) =>
  page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: title, exact: true }) });

/** The toast, not the audit log's row for the same change. */
const toast = (page: Page, text: string) =>
  page.locator("[data-sonner-toast]").filter({ hasText: text });

const detail = (token: string, org: Org, project: Project) =>
  call(`/orgs/${org.id}/projects/${project.id}`, { token });

const slugOf = async (token: string, org: Org, project: Project) =>
  (await detail(token, org, project)).slug as string;

const remove = (token: string, org: Org, project: Project, confirm: string) =>
  call(`/orgs/${org.id}/projects/${project.id}`, {
    token,
    method: "DELETE",
    body: { confirm },
  });

test.describe("deleting a project", () => {
  /** Opens the dialog, and returns what it holds. The page behind a modal is hidden from roles, so read it first. */
  async function openDialog(page: Page, name: string) {
    await act.click(
      section(page, "Delete project").getByRole("button", {
        name: "Delete project…",
      }),
    );
    const dialog = page.getByRole("dialog", { name: `Delete ${name}?` });
    return {
      dialog,
      confirm: dialog.getByRole("button", {
        name: "Delete project",
        exact: true,
      }),
    };
  }

  test("only an owner sees it, the slug must be typed, and it starts a grace period @local", async ({
    owner,
    as,
  }) => {
    const { page, org, user } = owner;
    const name = `qa-delete-${rand()}`;
    const project = await createProject(user.token, org.id, name, [ORIGIN]);
    const keep = await createProject(user.token, org.id, `qa-keep-${rand()}`, [
      "https://keep.test",
    ]);
    const slug = await slugOf(user.token, org, project);
    const adminUser = await addMember(user, org.id, "admin");
    const admin = await as(adminUser);

    // An admin may pause the project, not delete it. The page only hides the button: the API refuses the call too.
    await admin.goto(`${owner.dash}/projects/${project.id}`);
    await expect(
      admin.getByRole("heading", { name: "Pause project" }),
    ).toBeVisible();
    await expect(
      admin.getByRole("heading", { name: "Delete project", exact: true }),
    ).toHaveCount(0);
    await expect(
      remove(adminUser.token, org, project, slug),
    ).rejects.toMatchObject({
      status: 403,
      body: { error: { code: "forbidden" } },
    });
    expect((await detail(user.token, org, project)).status).toBe("active");

    await page.goto(`${owner.dash}/projects/${project.id}`);
    // The page says what it does, for how long it can be undone, and how.
    const zone = section(page, "Delete project");
    await expect(zone).toContainText("erases it for good after 7 days");
    await expect(zone).toContainText("Contact support within the 7 days");
    await expect(zone).toContainText(project.id);
    const { dialog, confirm } = await openDialog(page, name);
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

    // It leaves for the list of projects, and says when the project will be erased and how to get it back.
    await expect(toast(page, "Project scheduled for deletion")).toContainText(
      "Contact support before then to restore it.",
    );
    await expect(page).toHaveURL(owner.dash);
    await expect(
      page.getByRole("heading", { level: 1, name: "Projects" }),
    ).toBeVisible();
    // Role queries skip the page it left (Next keeps previous routes in the DOM, hidden).
    await expect(page.getByRole("link", { name: keep.name })).toBeVisible();
    await expect(page.getByRole("link", { name })).toHaveCount(0);

    // Hidden for everyone at once, the owner and the admin alike.
    for (const token of [user.token, adminUser.token]) {
      await expect(detail(token, org, project)).rejects.toMatchObject({
        status: 404,
      });
    }
    const listed = await call(`/orgs/${org.id}/projects`, {
      token: user.token,
    });
    expect(listed.projects.map((p: { id: string }) => p.id)).toEqual([keep.id]);
    // A second delete is a 404, not a second grace period.
    await expect(remove(user.token, org, project, slug)).rejects.toMatchObject({
      status: 404,
    });

    // The widget on the customer's site is refused: its key belongs to a project that is gone.
    const refused = await call("/sessions", {
      method: "POST",
      headers: { "x-public-key": project.publicKey, origin: ORIGIN },
      body: { url: `${ORIGIN}/` },
    }).catch((error: unknown) => error);
    expect(refused).toBeInstanceOf(ApiError);
    expect(refused).toMatchObject({
      status: 401,
      body: { error: "invalid_key" },
    });

    // Its page finds nothing, and the audit log says who asked.
    await page.goto(`${owner.dash}/projects/${project.id}`);
    await expect(
      page.getByText(/Not found|no longer exists/i).first(),
    ).toBeVisible();
    await page.goto(`${owner.dash}/settings`);
    await expect(
      section(page, "Audit log").getByRole("row", {
        name: /project\.deletion_requested/,
      }),
    ).toContainText("QA owner");
  });

  test("cancelling the dialog deletes nothing and forgets what was typed @local", async ({
    owner,
  }) => {
    const { page, org, user } = owner;
    const name = `qa-cancel-${rand()}`;
    const project = await createProject(user.token, org.id, name, [ORIGIN]);
    const slug = await slugOf(user.token, org, project);
    const url = `${owner.dash}/projects/${project.id}`;
    await page.goto(url);
    await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();

    const first = await openDialog(page, name);
    await first.dialog.getByLabel(`Type ${slug} to confirm`).fill(slug);
    await expect(first.confirm).toBeEnabled();
    await first.dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(first.dialog).toBeHidden();

    const second = await openDialog(page, name);
    await expect(
      second.dialog.getByLabel(`Type ${slug} to confirm`),
    ).toHaveValue("");
    await expect(second.confirm).toBeDisabled();
    expect((await detail(user.token, org, project)).status).toBe("active");
    await expect(page).toHaveURL(url);
  });

  test("a paused project can be deleted, and the other project's sessions stay @local", async ({
    owner,
  }) => {
    const { page, org, user } = owner;
    const doomed = await createProject(
      user.token,
      org.id,
      `qa-doomed-${rand()}`,
      [ORIGIN],
    );
    const keep = await createProject(user.token, org.id, `qa-keep-${rand()}`, [
      ORIGIN,
    ]);
    const gone = await record(doomed, {
      url: `${ORIGIN}/cart`,
      userId: "doomed-reporter",
    });
    await record(keep, { url: `${ORIGIN}/pay`, userId: "keeper" });
    await call(`/orgs/${org.id}/projects/${doomed.id}`, {
      token: user.token,
      method: "PATCH",
      body: { status: "suspended" },
    });

    await page.goto(`${owner.dash}/sessions`);
    await expectRows(page, ["doomed-reporter", "keeper"]);

    await remove(
      user.token,
      org,
      doomed,
      await slugOf(user.token, org, doomed),
    );

    // Its sessions went from every list with it, and cannot be opened by their ids; the other project's did not.
    await page.goto(`${owner.dash}/sessions`);
    await expectRows(page, ["keeper"]);
    await expect(
      call(`/orgs/${org.id}/sessions/${gone}`, { token: user.token }),
    ).rejects.toMatchObject({ status: 404 });
    await page.goto(`${owner.dash}/sessions/${gone}`);
    await expect(
      page.getByText(/Not found|no longer exists/i).first(),
    ).toBeVisible();
  });
});
