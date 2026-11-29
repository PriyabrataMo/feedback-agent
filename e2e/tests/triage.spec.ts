import type { Page } from "@playwright/test";
import { act, hydrated } from "../support/act";
import {
  addMember,
  call,
  createProject,
  type Org,
  type User,
} from "../support/api";
import { expectAccessible } from "../support/axe";
import { expect, test, type Owner } from "../support/fixtures";
import type { TestDb } from "../support/db";
import { column, expectRows } from "../support/sessions";

/**
 * Triage: a session's state, priority and assignee, on its page and in bulk from the list, the filters for each,
 * saved views in the sidebar and the command menu. Every change is checked where it lands: the API's answer and
 * the audit log, not only the screen.
 */

type Triaged = {
  triage: string;
  assigneeId: string | null;
  priority: string | null;
};

const session = (user: User, org: Org, id: string) =>
  call<Triaged>(`/orgs/${org.id}/sessions/${id}`, { token: user.token });

const audit = async (user: User, org: Org) =>
  (
    await call<{
      events: {
        action: string;
        target: Record<string, string> | null;
        meta: Record<string, unknown> | null;
      }[];
    }>(`/orgs/${org.id}/audit`, { token: user.token })
  ).events;

/** Sessions as the API stored them before triage existed: no `triage`, `assignee_id` or `priority` at all. */
async function seed({ user, org }: Owner, db: TestDb, reporters: string[]) {
  const project = await createProject(user.token, org.id, "Shop", [
    "https://shop.test",
  ]);
  const ids = await db.seed(
    org.id,
    project.id,
    reporters.map((reporter, i) => ({
      reporter,
      minutesAgo: 60 * 30 + i, // older than a day: nothing new arrives in the middle of a test
      summary: `Report from ${reporter}`,
    })),
  );
  return Object.fromEntries(reporters.map((r, i) => [r, ids[i]!]));
}

const states = (page: Page) => column(page, "State");

test.describe("triage a session", () => {
  test("from its page with the menus and the keyboard; it is saved and audited @local", async ({
    owner,
    db,
  }) => {
    const { page, user, org, dash } = owner;
    const member = await addMember(user, org.id, "member");
    const { ann } = await seed(owner, db, ["ann"]);
    await page.goto(`${dash}/sessions/${ann}`);

    const triage = page.getByRole("group", { name: "Triage" });
    const state = triage.getByRole("button", { name: /^State:/ });
    // A session from before triage reads as new, unassigned, with no priority.
    await expect(state).toHaveAccessibleName("State: New");
    await expect(
      triage.getByRole("button", { name: "Priority: No priority" }),
    ).toBeVisible();
    await expect(
      triage.getByRole("button", { name: "Assignee: Unassigned" }),
    ).toBeVisible();

    // 3 is "In progress".
    await hydrated(state);
    await page.keyboard.press("3");
    await expect(state).toHaveAccessibleName("State: In progress");
    await expect(page.getByText("State set to In progress")).toBeVisible();
    await expect
      .poll(async () => (await session(user, org, ann)).triage)
      .toBe("in_progress");

    // The priority menu, by mouse.
    await triage.getByRole("button", { name: /^Priority:/ }).click();
    await page.getByRole("menuitemradio", { name: /Urgent/ }).click();
    await expect(
      triage.getByRole("button", { name: "Priority: Urgent" }),
    ).toBeVisible();

    // `a` opens the assignee menu; the member is in it. (Keys wait for the last menu to close: until then they are its.)
    const menu = page.getByRole("menu");
    await expect(menu).toHaveCount(0);
    await page.keyboard.press("a");
    await expect(menu).toBeVisible();
    await menu.getByRole("menuitemradio", { name: "QA member" }).click();
    await expect(menu).toHaveCount(0);
    await expect(
      triage.getByRole("button", { name: "Assignee: QA member" }),
    ).toBeVisible();

    // `i` takes it.
    await page.keyboard.press("i");
    await expect
      .poll(async () => (await session(user, org, ann)).assigneeId)
      .toBe(user.id);

    // The page after a reload says the same as the API.
    await page.reload();
    await expect(state).toHaveAccessibleName("State: In progress");
    await expect(
      triage.getByRole("button", { name: "Priority: Urgent" }),
    ).toBeVisible();
    expect(await session(user, org, ann)).toMatchObject({
      triage: "in_progress",
      priority: "urgent",
      assigneeId: user.id,
    });

    // One audit event per change, each saying what it was before.
    const events = (await audit(user, org)).filter(
      (e) => e.target?.session_id === ann,
    );
    expect(
      events.map((e) => [e.action, e.meta?.from, e.meta?.to]).reverse(),
    ).toEqual([
      ["session.triaged", "new", "in_progress"],
      ["session.prioritized", null, "urgent"],
      ["session.assigned", null, member.id],
      ["session.assigned", member.id, user.id],
    ]);
    await expectAccessible(page, "session page with the triage bar");
  });

  test("a viewer reads the triage but cannot change it @local", async ({
    owner,
    db,
    as,
  }) => {
    const { user, org, dash } = owner;
    const { ann } = await seed(owner, db, ["ann"]);
    await call(`/orgs/${org.id}/sessions/${ann}`, {
      token: user.token,
      method: "PATCH",
      body: { triage: "triaged", priority: "low" },
    });
    const viewer = await as(await addMember(user, org.id, "viewer"));
    await viewer.goto(`${dash}/sessions/${ann}`);
    const triage = viewer.getByRole("definition").filter({ hasText: "Low" });
    await expect(triage).toBeVisible();
    await expect(viewer.getByText("Triaged", { exact: true })).toBeVisible();
    await expect(viewer.getByRole("button", { name: /^State:/ })).toHaveCount(
      0,
    );
    // The keys do nothing for a viewer, and the list has no boxes to tick.
    await viewer.keyboard.press("4");
    expect((await session(user, org, ann)).triage).toBe("triaged");
    await viewer.goto(`${dash}/sessions`);
    await expectRows(viewer, ["ann"]);
    await expect(viewer.getByRole("checkbox")).toHaveCount(0);
  });
});

test.describe("triage in the list", () => {
  test("tick rows, change them at once, and the filters and the inbox follow @local", async ({
    owner,
    db,
  }) => {
    const { page, user, org, dash } = owner;
    const ids = await seed(owner, db, ["ann", "bob", "cy"]);
    await page.goto(`${dash}/sessions`);
    await expectRows(page, ["ann", "bob", "cy"]);
    expect(await states(page)()).toEqual(["New", "New", "New"]);
    const inbox = page
      .getByRole("navigation", { name: "Organisation" })
      .getByRole("link", { name: /New reports/ });
    await expect(inbox).toContainText("3");

    await act.click(page.getByRole("checkbox", { name: /Report from ann/ }));
    await page.getByRole("checkbox", { name: /Report from bob/ }).check();
    const bar = page.getByRole("region", { name: "Bulk triage" });
    await expect(bar).toContainText("2 selected");
    await bar.getByRole("button", { name: "State" }).click();
    await page.getByRole("menuitemradio", { name: /Resolved/ }).click();
    await expect(
      page.getByText("State set to Resolved for 2 sessions"),
    ).toBeVisible();
    await expect(bar).toHaveCount(0); // done: the ticks are cleared
    for (const id of [ids.ann!, ids.bob!])
      await expect
        .poll(async () => (await session(user, org, id)).triage)
        .toBe("resolved");
    expect((await session(user, org, ids.cy!)).triage).toBe("new");
    await expect(inbox).toContainText("1");

    // The same change was audited once per session, marked as a bulk one.
    const bulk = (await audit(user, org)).filter(
      (e) => e.action === "session.triaged" && e.meta?.bulk === true,
    );
    expect(bulk.map((e) => e.target?.session_id).sort()).toEqual(
      [ids.ann, ids.bob].sort(),
    );

    // The Triage filter: open leaves only cy, resolved only the other two.
    const filter = page.getByRole("combobox", { name: "Triage", exact: true });
    await act.select(filter, "open");
    await expect(page).toHaveURL(/triage=open/);
    await expectRows(page, ["cy"]);
    await act.select(filter, "resolved");
    await expectRows(page, ["ann", "bob"]);

    // The keyboard: j to the first row, x ticks it, i assigns it to me.
    await act.select(filter, "");
    await expectRows(page, ["ann", "bob", "cy"]);
    await page.locator("main").click({ position: { x: 4, y: 4 } });
    await page.keyboard.press("j");
    await page.keyboard.press("x");
    await expect(bar).toContainText("1 selected");
    await page.keyboard.press("i");
    await expect(page.getByText(/^Assigned to (?!me$)/)).toBeVisible();
    const first = (await column(page, "Reporter")())[0]!;
    await expect
      .poll(async () => (await session(user, org, ids[first]!)).assigneeId)
      .toBe(user.id);

    // Assignee: me, and the sidebar's "Assigned to me" counts the open ones.
    await act.select(
      page.getByRole("combobox", { name: "Assignee", exact: true }),
      "me",
    );
    await expectRows(page, [first]);
    await expectAccessible(page, "sessions list with the triage columns");
  });
});

test.describe("saved views", () => {
  test("save the filters under a name, open, rename, share and delete it @local", async ({
    owner,
    db,
    as,
  }) => {
    const { page, user, org, dash } = owner;
    const ids = await seed(owner, db, ["ann", "bob"]);
    await call(`/orgs/${org.id}/sessions/${ids.bob}`, {
      token: user.token,
      method: "PATCH",
      body: { priority: "urgent" },
    });
    const sidebar = page.getByRole("navigation", { name: "Organisation" });
    await page.goto(`${dash}/sessions?priority=urgent&triage=open`);
    await expectRows(page, ["bob"]);

    await act.click(page.getByRole("button", { name: "Save view" }));
    const dialog = page.getByRole("dialog", { name: "Save view" });
    await dialog.getByLabel("Name").fill("Urgent and open");
    await dialog.getByRole("button", { name: "Save view" }).click();
    await expect(page.getByText("View saved", { exact: true })).toBeVisible();
    const link = sidebar.getByRole("link", { name: "Urgent and open" });
    await expect(link).toHaveAttribute("aria-current", "page");

    // Somewhere else, the view brings the filters back.
    await page.goto(`${dash}/sessions`);
    await expectRows(page, ["ann", "bob"]);
    await expect(link).not.toHaveAttribute("aria-current", "page");
    await act.click(link);
    await expect(page).toHaveURL(/priority=urgent/);
    await expect(page).toHaveURL(/triage=open/);
    await expectRows(page, ["bob"]);
    await expect(link).toHaveAttribute("aria-current", "page");

    // A member does not see a personal view.
    const member = await as(await addMember(user, org.id, "member"));
    await member.goto(`${dash}/sessions`);
    await expectRows(member, ["ann", "bob"]);
    await expect(
      member.getByRole("link", { name: "Urgent and open" }),
    ).toHaveCount(0);

    // Rename, then share it with the organisation: the member sees it under Shared views.
    const options = sidebar.getByRole("button", {
      name: "Options for Urgent and open",
    });
    await act.click(options);
    await page.getByRole("menuitem", { name: "Rename" }).click();
    const rename = page.getByRole("dialog", { name: "Rename view" });
    await rename.getByLabel("Name").fill("Hot");
    await rename.getByRole("button", { name: "Rename" }).click();
    await expect(sidebar.getByRole("link", { name: "Hot" })).toBeVisible();
    await sidebar.getByRole("button", { name: "Options for Hot" }).click();
    await page
      .getByRole("menuitem", { name: "Share with the organisation" })
      .click();
    await expect(page.getByText("View shared", { exact: true })).toBeVisible();
    await member.reload();
    await expect(
      member
        .getByRole("navigation", { name: "Organisation" })
        .getByRole("link", { name: "Hot" }),
    ).toBeVisible();
    await expect(
      member.getByRole("button", { name: "Options for Hot" }),
    ).toHaveCount(0); // not theirs to change

    // Delete it, after a confirmation.
    await sidebar.getByRole("button", { name: "Options for Hot" }).click();
    await page.getByRole("menuitem", { name: "Delete" }).click();
    await page
      .getByRole("dialog", { name: "Delete “Hot”?" })
      .getByRole("button", { name: "Delete view" })
      .click();
    await expect(sidebar.getByRole("link", { name: "Hot" })).toHaveCount(0);
    // The sidebar drops it at once; the API has it gone once the delete is saved.
    await expect
      .poll(
        async () =>
          (
            await call<{ views: unknown[] }>(`/orgs/${org.id}/views`, {
              token: user.token,
            })
          ).views.length,
      )
      .toBe(0);
    expect(
      (await audit(user, org))
        .map((e) => e.action)
        .filter((a) => a.startsWith("view.")),
    ).toEqual(["view.deleted", "view.updated", "view.updated", "view.created"]);
  });
});

test.describe("the command menu and the shortcuts", () => {
  test("Ctrl K goes anywhere, searches and triages the session on screen; ? lists the keys; g s goes to sessions @local", async ({
    owner,
    db,
  }) => {
    const { page, user, org, dash } = owner;
    const { ann } = await seed(owner, db, ["ann"]);
    await page.goto(dash);
    const menu = page.getByRole("dialog", { name: "Command menu" });
    const input = menu.getByRole("combobox");

    await act.click(page.getByRole("button", { name: "Open command menu" }));
    await expect(menu).toBeVisible();
    await expectAccessible(page, "command menu");
    await page.keyboard.press("Escape");
    await expect(menu).toHaveCount(0);

    await page.keyboard.press("Control+k");
    await input.fill("members");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(`${dash}/members`);

    await page.keyboard.press("Control+k");
    await input.fill("Report from");
    await expect(
      menu.getByRole("option", { name: /Search sessions for/ }),
    ).toBeVisible();
    await menu.getByRole("option", { name: /Search sessions for/ }).click();
    await expect(page).toHaveURL(/\/sessions\?q=Report\+from/);
    await expectRows(page, ["ann"]);

    // On a session's page the menu triages it.
    await page.goto(`${dash}/sessions/${ann}`);
    await expect(
      page.getByRole("button", { name: "State: New" }),
    ).toBeVisible();
    await page.keyboard.press("Control+k");
    await input.fill("ignored");
    await menu.getByRole("option", { name: /Set state to Ignored/ }).click();
    await expect(
      page.getByRole("button", { name: "State: Ignored" }),
    ).toBeVisible();
    await expect
      .poll(async () => (await session(user, org, ann)).triage)
      .toBe("ignored");

    await page.locator("main").click({ position: { x: 4, y: 4 } });
    await page.keyboard.press("?");
    const help = page.getByRole("dialog", { name: "Keyboard shortcuts" });
    await expect(help).toContainText("Open the command menu");
    await page.keyboard.press("Escape");
    await expect(help).toHaveCount(0);

    // `g` then `s`, and the session page's own `s` (the state menu) does not open on the way.
    await page.keyboard.press("g");
    await page.keyboard.press("s");
    await expect(page).toHaveURL(`${dash}/sessions`);
    await expect(page.getByRole("menu")).toHaveCount(0);
  });

  test("the menu opens at once on a page that has not read the members @local", async ({
    owner,
  }) => {
    const { page, dash } = owner;
    await page.goto(dash);
    await expect(
      page.getByRole("heading", { level: 1, name: "Projects" }),
    ).toBeVisible();
    await hydrated(page.getByRole("button", { name: "Open command menu" }));
    const asked: string[] = [];
    page.on("request", (request) => {
      if (/\/orgs\/[^/]+\/members$/.test(new URL(request.url()).pathname))
        asked.push(request.url());
    });
    await page.keyboard.press("Control+k");
    await expect(
      page.getByRole("dialog", { name: "Command menu" }),
    ).toBeVisible();
    // Only a triage command names people. Waiting for the list kept the menu shut for a second on most pages.
    expect(asked).toEqual([]);
  });
});
