import type { Page } from "@playwright/test";
import { createProject } from "../support/api";
import { act, hydrated } from "../support/act";
import type { Seeded, TestDb } from "../support/db";
import { expect, test, type Owner } from "../support/fixtures";
import { expectRows, inOrder, query } from "../support/sessions";

const ORIGIN = "https://shop.test";
const DAY = 24 * 60;

/** `u000` to `u(n-1)`: the reporters of `many()`, newest first. */
const names = (from: number, to: number) =>
  Array.from(
    { length: to - from },
    (_, i) => `u${String(from + i).padStart(3, "0")}`,
  );

/**
 * `n` sessions in one project, ten minutes apart: u000 the newest. `extra` adds sessions of other kinds.
 * They start two days ago. The platform's and the organisation's daily session ceilings count what started in
 * the last 24 hours, so hundreds seeded as recent would turn away the specs that start real sessions.
 */
async function many(
  { user, org }: Owner,
  db: TestDb,
  n: number,
  extra: Seeded[] = [],
) {
  const project = await createProject(user.token, org.id, "Scale", [ORIGIN]);
  await db.seed(org.id, project.id, [
    ...names(0, n).map((reporter, i) => ({
      reporter,
      minutesAgo: 2 * DAY + 5 + i * 10,
    })),
    ...extra,
  ]);
  return project;
}

/** The browser's own requests for the list (the first page comes with the page, so it makes none). */
function listRequests(page: Page) {
  const seen: URL[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (/^\/api\/bff\/v1\/orgs\/[^/]+\/sessions$/.test(url.pathname))
      seen.push(url);
  });
  return seen;
}

test.describe("the sessions list at scale", () => {
  test("loads fifty, then more, in order and with the count of all of them @local", async ({
    owner,
    db,
  }) => {
    await many(owner, db, 120);
    const { page } = owner;
    const asked = listRequests(page);

    await page.goto(`${owner.dash}/sessions`);
    await expect(
      page.getByText("Showing 50 of 120 sessions", { exact: true }),
    ).toBeVisible();
    expect(await inOrder(page)()).toEqual(names(0, 50));
    expect(asked).toEqual([]); // the first page came with the page, not from a second trip

    await act.click(page.getByRole("button", { name: "Load more" }));
    await expect(
      page.getByText("Showing 100 of 120 sessions", { exact: true }),
    ).toBeVisible();
    expect(await inOrder(page)()).toEqual(names(0, 100)); // no gap and no repeat at the page boundary
    expect(asked).toHaveLength(1);
    expect(asked[0]!.searchParams.get("cursor")).toBeTruthy();

    await page.getByRole("button", { name: "Load more" }).click();
    await expect(page.getByText("120 sessions", { exact: true })).toBeVisible();
    expect(await inOrder(page)()).toEqual(names(0, 120));
    await expect(page.getByRole("button", { name: "Load more" })).toHaveCount(
      0,
    );
  });

  test("oldest first pages in from the other end, and the order is in the address @local", async ({
    owner,
    db,
  }) => {
    await many(owner, db, 70);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions?order=asc`);
    await expect(
      page.getByText("Showing 50 of 70 sessions", { exact: true }),
    ).toBeVisible();
    expect(await inOrder(page)()).toEqual(names(20, 70).reverse());
    await expect(
      page.getByRole("columnheader", { name: "Created" }),
    ).toHaveAttribute("aria-sort", "ascending");

    await act.click(page.getByRole("button", { name: "Load more" }));
    await expect(page.getByText("70 sessions", { exact: true })).toBeVisible();
    expect(await inOrder(page)()).toEqual(names(0, 70).reverse());
  });

  test("search and filters reach every session, not only the ones that are loaded @local", async ({
    owner,
    db,
  }) => {
    // Two sessions far beyond the first page: one old and abandoned, one older still and never ended.
    await many(owner, db, 120, [
      {
        reporter: "needle",
        minutesAgo: 3 * DAY,
        status: "abandoned",
        summary: "Checkout hangs on pay",
      },
      { reporter: "ghost", minutesAgo: 20 * DAY, status: "active" },
    ]);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions`);
    await expect(
      page.getByText("Showing 50 of 122 sessions", { exact: true }),
    ).toBeVisible();
    expect(await inOrder(page)()).not.toContain("needle");

    const search = page.getByRole("searchbox", { name: "Search sessions" });
    await search.fill("needle");
    await search.press("Enter");
    await expectRows(page, ["needle"]);
    await expect(page.getByText("1 session", { exact: true })).toBeVisible();

    await page.goto(`${owner.dash}/sessions?q=hangs%20on`); // the summary
    await expectRows(page, ["needle"]);

    await page.goto(`${owner.dash}/sessions?status=active`);
    await expectRows(page, ["ghost"]);
    await page.goto(`${owner.dash}/sessions?range=7`); // a week: all but ghost
    await expect(
      page.getByText("Showing 50 of 121 sessions", { exact: true }),
    ).toBeVisible();
    await page.goto(`${owner.dash}/sessions?range=30&status=abandoned`);
    await expectRows(page, ["needle"]);

    // And from the controls, once the page is up.
    await page.goto(`${owner.dash}/sessions`);
    await expect(page.getByText("Showing 50 of 122")).toBeVisible();
    await act.select(
      page.getByRole("combobox", { name: "Status", exact: true }),
      "active",
    );
    await expectRows(page, ["ghost"]);
  });

  test("each filter is its own cache entry: going back to one does not ask again @local", async ({
    owner,
    db,
  }) => {
    await many(owner, db, 60);
    const { page } = owner;
    const asked = listRequests(page);
    await page.goto(`${owner.dash}/sessions`);
    await expect(page.getByText("Showing 50 of 60 sessions")).toBeVisible();
    const status = page.getByRole("combobox", { name: "Status", exact: true });

    await act.select(status, "ended");
    await expect.poll(() => asked.length).toBe(1);
    expect(asked[0]!.searchParams.get("status")).toBe("ended");
    await expect(page.getByText("Showing 50 of 60 sessions")).toBeVisible();

    await status.selectOption(""); // the list the server sent with the page, still fresh
    await expect(page).not.toHaveURL(/status=/);
    await status.selectOption("ended"); // and this one again
    await expect(page).toHaveURL(/status=ended/);
    await expect(page.getByText("Showing 50 of 60 sessions")).toBeVisible();
    expect(asked).toHaveLength(1);
  });

  test("opens from the sidebar, the list already warmed by hovering the link @local", async ({
    owner,
    db,
  }) => {
    await many(owner, db, 60);
    const { page } = owner;
    const asked = listRequests(page);
    await page.goto(owner.dash); // the Projects page
    const link = page
      .getByRole("navigation", { name: "Organisation" })
      .getByRole("link", { name: "Sessions" });
    await hydrated(link); // hovering warms the data once React has attached to the link
    await link.hover();
    await expect.poll(() => asked.length).toBe(1); // the first page, nothing more, in the shape the list reads
    expect(asked[0]!.searchParams.get("limit")).toBe("50");
    expect(asked[0]!.searchParams.has("cursor")).toBe(false);

    await link.click();
    await expect(page).toHaveURL(/\/sessions$/);
    await expect(page.getByText("Showing 50 of 60 sessions")).toBeVisible();
    expect(await inOrder(page)()).toEqual(names(0, 50));
    expect(asked).toHaveLength(1);
  });

  test("a page that fails to load says so, keeps what is shown, and loads on the next try @local", async ({
    owner,
    db,
  }) => {
    await many(owner, db, 60);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions`);
    await expect(page.getByText("Showing 50 of 60 sessions")).toBeVisible();
    let broken = true;
    await page.route("**/api/bff/v1/orgs/*/sessions?*cursor=*", (route) =>
      broken
        ? route.fulfill({
            status: 500,
            contentType: "application/json",
            body: JSON.stringify({
              error: { code: "internal", message: "no" },
            }),
          })
        : route.continue(),
    );

    await act.click(page.getByRole("button", { name: "Load more" }));
    await expect(page.getByRole("main").getByRole("alert")).toContainText(
      "Could not load more sessions",
    );
    expect(await inOrder(page)()).toEqual(names(0, 50));

    broken = false;
    await page.getByRole("button", { name: "Load more" }).click();
    await expect(page.getByText("60 sessions", { exact: true })).toBeVisible();
    expect(await inOrder(page)()).toEqual(names(0, 60));
  });

  test("an organisation with no sessions says so @local", async ({ owner }) => {
    await owner.page.goto(`${owner.dash}/sessions`);
    await expect(
      owner.page.getByRole("heading", { name: "No sessions yet" }),
    ).toBeVisible();
    await expect(
      owner.page.getByRole("button", { name: "Load more" }),
    ).toHaveCount(0);
  });

  test("the first page of the list is in the page itself @local", async ({
    owner,
    db,
  }) => {
    await many(owner, db, 5);
    const html = await (
      await owner.page.request.get(`${owner.dash}/sessions?order=asc`)
    ).text();
    // As rows of the table, and in the oldest-first order the address asked for, so it was the server that asked.
    const rows = [...html.matchAll(/<td[^>]*>(u\d{3})<\/td>/g)].map(
      (m) => m[1],
    );
    expect(rows).toEqual(names(0, 5).reverse());
  });
});

test.describe("search keeps the other filters", () => {
  /** Alpha: ann (ended now), olga (ended 10 days ago), abe (abandoned). Beta: bob, ida (40 days ago), cy (recording). */
  async function seed({ user, org }: Owner, db: TestDb) {
    const alpha = await createProject(user.token, org.id, "Alpha", [ORIGIN]);
    const beta = await createProject(user.token, org.id, "Beta", [ORIGIN]);
    await db.seed(org.id, alpha.id, [
      { reporter: "ann", minutesAgo: 5 },
      { reporter: "olga", minutesAgo: 10 * DAY },
      { reporter: "abe", minutesAgo: 20, status: "abandoned" },
    ]);
    await db.seed(org.id, beta.id, [
      { reporter: "bob", minutesAgo: 5 },
      { reporter: "ida", minutesAgo: 40 * DAY },
      { reporter: "cy", minutesAgo: 20, status: "active" },
    ]);
    return { alpha, beta };
  }

  test("the header search narrows the list on screen instead of starting over @local", async ({
    owner,
    db,
  }) => {
    const { beta } = await seed(owner, db);
    const { page } = owner;
    await page.goto(
      `${owner.dash}/sessions?project=${beta.id}&status=ended&range=30&order=asc`,
    );
    await expectRows(page, ["bob"]);
    const search = page.getByRole("searchbox", { name: "Search sessions" });

    await search.fill("bob");
    await search.press("Enter");
    await expect.poll(query(page)).toEqual({
      project: beta.id,
      status: "ended",
      range: "30",
      order: "asc",
      q: "bob",
    });
    await expectRows(page, ["bob"]);

    // ida matches by name but is 40 days old: the date filter is still in force.
    await search.fill("ida");
    await search.press("Enter");
    await expect(
      page.getByRole("heading", { name: "No sessions match these filters" }),
    ).toBeVisible();
    await expect.poll(query(page)).toMatchObject({ q: "ida", range: "30" });

    // Clearing the search leaves the rest.
    await act.click(page.getByRole("button", { name: "Clear “ida”" }));
    await expect.poll(query(page)).toEqual({
      project: beta.id,
      status: "ended",
      range: "30",
      order: "asc",
    });
    await expectRows(page, ["bob"]);
  });

  test("and it works, and the controls wait, before the page is interactive @local", async ({
    owner,
    db,
  }) => {
    await seed(owner, db);
    const { page } = owner;
    // Hold the page's scripts: what a slow connection looks like. The streamed HTML needs none of them.
    let release!: () => void;
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route("**/_next/static/**/*.js", async (route) => {
      await held;
      await route.continue();
    });

    await page.goto(`${owner.dash}/sessions?status=ended`, {
      waitUntil: "domcontentloaded",
    });
    await expectRows(page, ["ann", "olga", "bob", "ida"]); // rendered by the server
    const status = page.getByRole("combobox", { name: "Status", exact: true });
    // A choice made now would be dropped when React attaches, so the control does not take one.
    await expect(status).toBeDisabled();
    await expect(
      page.getByRole("combobox", { name: "Created", exact: true }),
    ).toBeDisabled();

    // The header search is a plain form: it works without any script, and takes the filters along.
    const search = page.getByRole("searchbox", { name: "Search sessions" });
    await search.fill("bob");
    await search.press("Enter");
    await expect.poll(query(page)).toEqual({ status: "ended", q: "bob" });
    await expectRows(page, ["bob"]);

    release();
    await expect(status).toBeEnabled(); // React has attached
    await status.selectOption("");
    await expect.poll(query(page)).toEqual({ q: "bob" });
    await expectRows(page, ["bob"]);
  });
});
