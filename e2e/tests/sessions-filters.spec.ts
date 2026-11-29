import type { Page } from "@playwright/test";
import { createProject, record } from "../support/api";
import { act } from "../support/act";
import { consoleErrors } from "../support/console";
import type { TestDb } from "../support/db";
import { expect, test, type Owner } from "../support/fixtures";
import { expectRows, inOrder, query } from "../support/sessions";

const ORIGIN = "https://shop.test";

/**
 * Six sessions in two projects, one of each kind the filters tell apart. Reporters name them:
 *   Alpha: ann (ended now), olga (ended 10 days ago), abe (abandoned)
 *   Beta:  bob (ended now), ida (ended 40 days ago), cy (still recording)
 */
async function seed({ user, org }: Owner, db: TestDb) {
  const alpha = await createProject(user.token, org.id, "Alpha", [ORIGIN]);
  const beta = await createProject(user.token, org.id, "Beta", [ORIGIN]);
  const make = (
    project: typeof alpha,
    path: string,
    userId: string,
    open = false,
  ) => record(project, { url: `${ORIGIN}/${path}`, userId, open });
  const ids = {
    ann: await make(alpha, "cart", "ann"),
    olga: await make(alpha, "old-cart", "olga"),
    abe: await make(alpha, "abandoned", "abe"),
    bob: await make(beta, "pay", "bob"),
    ida: await make(beta, "ancient", "ida"),
    cy: await make(beta, "live", "cy", true),
  };
  await db.adjust(ids.olga, { ageDays: 10 });
  await db.adjust(ids.ida, { ageDays: 40 });
  await db.adjust(ids.abe, { status: "abandoned" });
  await db.adjust(ids.bob, { summary: "Pay button does nothing" });
  return { alpha, beta, ids };
}

const ALL = ["ann", "olga", "abe", "bob", "ida", "cy"];

const controls = (page: Page) => ({
  project: page.getByRole("combobox", { name: "Project", exact: true }),
  status: page.getByRole("combobox", { name: "Status", exact: true }),
  range: page.getByRole("combobox", { name: "Created", exact: true }),
});

async function open(page: Page, path: string) {
  await page.goto(path);
  await expectRows(page, ALL);
  await act.click(controls(page).status); // the controls take input once React has attached to them
}

test.describe("sessions list", () => {
  test("shows every session with its status @local", async ({ owner, db }) => {
    await seed(owner, db);
    await owner.page.goto(`${owner.dash}/sessions`);
    await expectRows(owner.page, ALL);
    await expect(
      owner.page.getByText("6 sessions", { exact: true }),
    ).toBeVisible();
    const statuses = await owner.page
      .locator("tbody tr td:first-child")
      .allTextContents();
    expect(statuses.map((s) => s.trim()).sort()).toEqual([
      "Abandoned",
      "Ended",
      "Ended",
      "Ended",
      "Ended",
      "Recording",
    ]);
  });

  test("the status filter narrows the list @local", async ({ owner, db }) => {
    await seed(owner, db);
    const { page } = owner;
    await open(page, `${owner.dash}/sessions`);
    const { status } = controls(page);

    await status.selectOption("ended");
    await expect(page).toHaveURL(/status=ended/);
    await expectRows(page, ["ann", "olga", "bob", "ida"]);
    await expect(page.getByText("4 sessions", { exact: true })).toBeVisible();

    await status.selectOption("active");
    await expectRows(page, ["cy"]);
    await expect(page.getByText("1 session", { exact: true })).toBeVisible();

    await status.selectOption("abandoned");
    await expectRows(page, ["abe"]);

    await status.selectOption("");
    await expect(page).not.toHaveURL(/status=/);
    await expectRows(page, ALL);
  });

  test("the date filter keeps the last day, week or month @local", async ({
    owner,
    db,
  }) => {
    await seed(owner, db);
    const { page } = owner;
    await open(page, `${owner.dash}/sessions`);
    const { range } = controls(page);

    await range.selectOption("1");
    await expect(page).toHaveURL(/range=1/);
    await expectRows(page, ["ann", "abe", "bob", "cy"]);

    await range.selectOption("7");
    await expectRows(page, ["ann", "abe", "bob", "cy"]);

    await range.selectOption("30");
    await expectRows(page, ["ann", "olga", "abe", "bob", "cy"]);

    await range.selectOption("");
    await expectRows(page, ALL);
  });

  test("the project filter shows one project's sessions @local", async ({
    owner,
    db,
  }) => {
    const { alpha, beta } = await seed(owner, db);
    const { page } = owner;
    await open(page, `${owner.dash}/sessions`);
    const { project } = controls(page);

    await project.selectOption({ label: "Beta" });
    await expect(page).toHaveURL(new RegExp(`project=${beta.id}`));
    await expectRows(page, ["bob", "ida", "cy"]);

    await project.selectOption({ label: "Alpha" });
    await expect(project).toHaveValue(alpha.id);
    await expectRows(page, ["ann", "olga", "abe"]);

    await project.selectOption({ label: "All projects" });
    await expect(page).not.toHaveURL(/project=/);
    await expectRows(page, ALL);
  });

  test("filters combine, and each one can be taken off again @local", async ({
    owner,
    db,
  }) => {
    const { beta } = await seed(owner, db);
    const { page } = owner;
    await open(page, `${owner.dash}/sessions`);
    const { project, status, range } = controls(page);

    await project.selectOption({ label: "Beta" });
    await status.selectOption("ended");
    await expectRows(page, ["bob", "ida"]);
    await range.selectOption("30");
    await expectRows(page, ["bob"]);
    await expect
      .poll(query(page))
      .toEqual({ project: beta.id, status: "ended", range: "30" });
    await expect(page.getByText("1 session", { exact: true })).toBeVisible();

    await status.selectOption("");
    await expectRows(page, ["bob", "cy"]);
    await range.selectOption("");
    await expectRows(page, ["bob", "ida", "cy"]);
    await expect(status).toHaveValue("");
    await expect(range).toHaveValue("");
    await expect(project).toHaveValue(beta.id);
  });

  test("opens already filtered from a link @local", async ({ owner, db }) => {
    const { beta } = await seed(owner, db);
    const { page } = owner;
    await page.goto(
      `${owner.dash}/sessions?project=${beta.id}&status=ended&range=30`,
    );
    await expectRows(page, ["bob"]);
    const { project, status, range } = controls(page);
    await expect(project).toHaveValue(beta.id);
    await expect(status).toHaveValue("ended");
    await expect(range).toHaveValue("30");

    // A project that is not this organisation's is ignored, not trusted.
    await page.goto(`${owner.dash}/sessions?project=prj_someone_elses`);
    await expectRows(page, ALL);
    await expect(project).toHaveValue("");
  });

  test("a link with junk filters shows the whole list, and nothing fails in the console @local", async ({
    owner,
    db,
  }) => {
    await seed(owner, db);
    const { page } = owner;
    const errors = consoleErrors(page);
    await page.goto(
      `${owner.dash}/sessions?status=bogus&project=prj_nope&range=zzz&order=sideways`,
    );
    await expectRows(page, ALL);
    const { project, status, range } = controls(page);
    await expect(project).toHaveValue("");
    await expect(status).toHaveValue("");
    await expect(range).toHaveValue("");
    await page.waitForLoadState("networkidle");
    expect(errors).toEqual([]);
  });

  test("Clear filters takes every filter, the search and the order off in one go @local", async ({
    owner,
    db,
  }) => {
    const { beta } = await seed(owner, db);
    const { page } = owner;
    const clear = page.getByRole("button", { name: "Clear filters" });
    await open(page, `${owner.dash}/sessions`);
    await expect(clear).toHaveCount(0); // nothing to clear

    await page.goto(
      `${owner.dash}/sessions?project=${beta.id}&status=ended&range=30&q=pay&order=asc`,
    );
    await expectRows(page, ["bob"]);
    await act.click(clear);
    await expectRows(page, ALL);
    await expect.poll(query(page)).toEqual({});
    const { project, status, range } = controls(page);
    await expect(project).toHaveValue("");
    await expect(status).toHaveValue("");
    await expect(range).toHaveValue("");
    await expect(clear).toHaveCount(0);

    // An empty result offers it too.
    await status.selectOption("active");
    await range.selectOption("1");
    await project.selectOption({ label: "Alpha" });
    await expect(
      page.getByRole("heading", { name: "No sessions match these filters" }),
    ).toBeVisible();
    await page
      .getByRole("main")
      .getByRole("button", { name: "Clear filters" })
      .last()
      .click();
    await expectRows(page, ALL);
    await expect.poll(query(page)).toEqual({});
  });

  test("an empty result explains itself @local", async ({ owner, db }) => {
    const { alpha } = await seed(owner, db);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions?project=${alpha.id}&status=active`); // Alpha has nothing recording
    await expect(
      page.getByRole("heading", { name: "No sessions match these filters" }),
    ).toBeVisible();
    await expect(
      page.getByText("Change or clear the filters above to see more."),
    ).toBeVisible();
  });

  test("search from the header matches reporter, page or summary, and Clear undoes it @local", async ({
    owner,
    db,
  }) => {
    await seed(owner, db);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions`);
    await expectRows(page, ALL);
    const search = page.getByRole("searchbox", { name: "Search sessions" });

    await search.fill("olga");
    await search.press("Enter");
    await expect(page).toHaveURL(/\/sessions\?q=olga$/);
    await expectRows(page, ["olga"]);
    await expect(page.getByText("1 session", { exact: true })).toBeVisible();

    const clear = page.getByRole("button", { name: "Clear “olga”" });
    await act.click(clear);
    await expect(page).toHaveURL(/\/sessions$/);
    await expectRows(page, ALL);
    await expect(clear).toBeHidden();

    await search.fill("/pay"); // a page
    await search.press("Enter");
    await expectRows(page, ["bob"]);

    await search.fill("does nothing"); // a summary
    await search.press("Enter");
    await expectRows(page, ["bob"]);

    await search.fill("zzz-nothing");
    await search.press("Enter");
    await expect(
      page.getByRole("heading", { name: "No sessions match these filters" }),
    ).toBeVisible();
    await act.click(page.getByRole("button", { name: "Clear “zzz-nothing”" }));
    await expectRows(page, ALL);
  });

  test("search and filters work together @local", async ({ owner, db }) => {
    await seed(owner, db);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions?q=cart`);
    await expectRows(page, ["ann", "olga"]); // the pages /cart and /old-cart
    await act.select(controls(page).range, "7");
    await expectRows(page, ["ann"]);
    await expect.poll(query(page)).toEqual({ q: "cart", range: "7" });
    await act.click(page.getByRole("button", { name: "Clear “cart”" }));
    await expectRows(page, ["ann", "abe", "bob", "cy"]); // the date filter stays
  });

  test("Created sorts the list newest or oldest first, and the order is in the address @local", async ({
    owner,
    db,
  }) => {
    await seed(owner, db);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions`);
    await expectRows(page, ALL);
    const created = page.getByRole("columnheader", { name: "Created" });
    const order = async () => (await inOrder(page)()).filter(Boolean);

    await expect(created).toHaveAttribute("aria-sort", "descending");
    expect((await order()).slice(-2)).toEqual(["olga", "ida"]); // 10 and 40 days old, oldest last

    await act.click(page.getByRole("button", { name: "Created" }));
    await expect(created).toHaveAttribute("aria-sort", "ascending");
    await expect(page).toHaveURL(/order=asc/);
    await expect
      .poll(async () => (await order()).slice(0, 2))
      .toEqual(["ida", "olga"]);

    // The address is the order: a reload keeps it.
    await page.reload();
    await expect(
      page.getByRole("columnheader", { name: "Created" }),
    ).toHaveAttribute("aria-sort", "ascending");
    await expect
      .poll(async () => (await order()).slice(0, 2))
      .toEqual(["ida", "olga"]);

    await act.click(page.getByRole("button", { name: "Created" }));
    await expect(created).toHaveAttribute("aria-sort", "descending");
    await expect(page).not.toHaveURL(/order=/);
    await expect
      .poll(async () => (await order()).slice(-2))
      .toEqual(["olga", "ida"]);

    // A list read a page at a time can only be in the order the server sends it, so no other column sorts.
    for (const name of [
      "Status",
      "Report",
      "Project",
      "Reporter",
      "Duration",
      "Ticket",
    ]) {
      await expect(page.getByRole("button", { name, exact: true })).toHaveCount(
        0,
      );
    }
  });

  test("Back and Forward step through the filters @local", async ({
    owner,
    db,
  }) => {
    await seed(owner, db);
    const { page } = owner;
    await open(page, `${owner.dash}/sessions`);
    const { status, range } = controls(page);

    await status.selectOption("ended");
    await expectRows(page, ["ann", "olga", "bob", "ida"]);
    await range.selectOption("7");
    await expectRows(page, ["ann", "bob"]);

    await page.goBack();
    await expect(page).toHaveURL(/status=ended$/);
    await expect(range).toHaveValue("");
    await expect(status).toHaveValue("ended");
    await expectRows(page, ["ann", "olga", "bob", "ida"]);

    await page.goBack();
    await expect(page).toHaveURL(/\/sessions$/);
    await expect(status).toHaveValue("");
    await expectRows(page, ALL);

    await page.goForward();
    await page.goForward();
    await expect(page).toHaveURL(/status=ended&range=7$/);
    await expect(range).toHaveValue("7");
    await expectRows(page, ["ann", "bob"]);
  });

  test("opening a session and coming back keeps the filters @local", async ({
    owner,
    db,
  }) => {
    await seed(owner, db);
    const { page } = owner;
    await open(page, `${owner.dash}/sessions`);
    await controls(page).status.selectOption("ended");
    await expectRows(page, ["ann", "olga", "bob", "ida"]);

    // A session's title is whatever the API gave it, so its row is found by the reporter and the title read from there.
    const link = page
      .getByRole("row")
      .filter({ hasText: "bob" })
      .getByRole("link")
      .first();
    const title = (await link.innerText()).trim();
    await link.click();
    await expect(page).toHaveURL(/\/sessions\/ses_/);
    await expect(
      page.getByRole("heading", { level: 1, name: title }),
    ).toBeVisible();

    await page.goBack();
    await expect(page).toHaveURL(/status=ended$/);
    await expect(controls(page).status).toHaveValue("ended");
    await expectRows(page, ["ann", "olga", "bob", "ida"]);
  });

  // The regression test. A project's sessions come from the API, so choosing a project waits on a request. The
  // list used to start the next change from the router's older view of the address, which undid the project when
  // a second filter followed within that wait, and the dropdown fell back to "All projects" meanwhile. The request
  // is held here (no timing involved) until both changes have been made. What the page shows meanwhile (the old
  // rows with "Updating…", or a skeleton) depends on how React schedules the render, so it is not asserted.
  test("a filter that waits on the API keeps what was chosen, and the next change builds on it @local", async ({
    owner,
    db,
  }) => {
    const { beta } = await seed(owner, db);
    const { page } = owner;
    let release!: () => void;
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route(
      "**/api/bff/v1/orgs/*/sessions?*project=*",
      async (route) => {
        await held;
        await route.continue();
      },
    );
    await open(page, `${owner.dash}/sessions`);
    const { project, status } = controls(page);

    await project.selectOption({ label: "Beta" });
    await expect(project).toHaveValue(beta.id); // not back to "All projects"
    await expect.poll(query(page)).toEqual({ project: beta.id });

    await status.selectOption("ended");
    await expect(status).toHaveValue("ended");
    await expect
      .poll(query(page))
      .toEqual({ project: beta.id, status: "ended" }); // the project is still in it
    await expect(project).toHaveValue(beta.id);

    release();
    await expectRows(page, ["bob", "ida"]); // Beta and ended: both took effect
    await expect(project).toHaveValue(beta.id);
    await expect(status).toHaveValue("ended");
    await expect(page.getByText("Updating…")).toBeHidden();
  });
});
