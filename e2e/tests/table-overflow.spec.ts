import type { Page } from "@playwright/test";
import { call, createProject, rand, record, SAID } from "../support/api";
import { expect, test } from "../support/fixtures";
import { spills } from "../support/layout";
import { provider } from "../support/providers";

/**
 * Long text in the sessions table stays inside its cell: the title truncates with an ellipsis (the whole title in a
 * tooltip) and nothing is drawn over the State column next to it. Measured from the boxes the browser laid out, at
 * the window widths people use (1024 px is a small laptop; 1760 px is a 1920 px screen with DevTools open), in both
 * themes.
 */

const WIDTHS = [1024, 1280, 1440, 1760, 1920];
const LONG_TITLE =
  "User unable to access expected features after signing in with a work account on the European storefront";
const TITLES = [LONG_TITLE, `${LONG_TITLE} ${LONG_TITLE}`, "Short", LONG_TITLE];
const LONG_PATH = `https://shop.test/${"account/settings/".repeat(6)}billing`;

/**
 * Each row's Report cell, with the boxes of what is in it (its link and its page path) and of the State cell after it,
 * in CSS px.
 */
const reportCells = (page: Page) =>
  page.evaluate(() => {
    const table = Array.from(document.querySelectorAll("table")).find((t) =>
      t.checkVisibility(),
    );
    if (!table) return [];
    const heads = Array.from(table.querySelectorAll("thead th")).map((th) =>
      th.textContent?.trim(),
    );
    const report = heads.indexOf("Report");
    const state = heads.indexOf("State");
    return Array.from(table.querySelectorAll("tbody tr")).map((row) => {
      const cell = row.children[report]!;
      const link = cell.querySelector("a")!;
      const path = link.nextElementSibling;
      const right = (el: Element | null) =>
        el?.checkVisibility() ? el.getBoundingClientRect().right : null;
      return {
        cell: cell.getBoundingClientRect().right,
        state: row.children[state]!.getBoundingClientRect().left,
        title: right(link),
        path: right(path),
        titleWidth: link.getBoundingClientRect().width,
        cut: link.scrollWidth > link.clientWidth + 1,
        ellipsis: getComputedStyle(link).textOverflow,
        tooltip: link.getAttribute("title"),
        text: link.textContent,
      };
    });
  });

/** The height of what each cell of a column holds: one line (or an icon), never wrapped. */
const heights = (page: Page, header: string) =>
  page.evaluate((header) => {
    const table = Array.from(document.querySelectorAll("table")).find((t) =>
      t.checkVisibility(),
    );
    if (!table) return [];
    const at = Array.from(table.querySelectorAll("thead th")).findIndex(
      (th) => th.textContent?.trim() === header,
    );
    return Array.from(table.querySelectorAll("tbody tr")).map((row) =>
      Math.round(
        row.children[at]!.firstElementChild!.getBoundingClientRect().height,
      ),
    );
  }, header);

for (const scheme of ["light", "dark"] as const) {
  test.describe(`${scheme} theme`, () => {
    test.use({ colorScheme: scheme });

    test("the sessions table keeps every report inside its column @local", async ({
      owner,
      db,
    }) => {
      const { page, org, user, dash } = owner;
      const project = await createProject(user.token, org.id, "Shop", [
        "https://shop.test",
      ]);
      const urls = [LONG_PATH, "https://shop.test/", LONG_PATH, LONG_PATH];
      const ids = await db.seed(
        org.id,
        project.id,
        TITLES.map((title, i) => ({
          minutesAgo: i + 1,
          reporter:
            i === 3 ? "dan-with-a-long-reporter-name@example.test" : `r${i}`,
          summary: `${title}.`,
          url: urls[i],
        })),
      );
      // The summary's title is what the list shows (an undrafted session reads "Summarising…").
      for (const [i, title] of TITLES.entries())
        await db.adjust(ids[i]!, { title });
      // Something in every triage column, as wide as it gets.
      await call(`/orgs/${org.id}/sessions/${ids[3]}`, {
        token: user.token,
        method: "PATCH",
        body: { priority: "urgent", assigneeId: user.id },
      });
      await call(`/orgs/${org.id}/sessions/${ids[0]}`, {
        token: user.token,
        method: "PATCH",
        body: { priority: "low" },
      });

      for (const view of ["", "?triage=new"]) {
        await page.goto(`${dash}/sessions${view}`);
        await expect(page.locator("table:visible tbody tr")).toHaveCount(4);
        for (const width of WIDTHS) {
          await page.setViewportSize({ width, height: 900 });
          const where = `${width} px, ${view || "every session"}`;
          await expect
            .poll(async () => (await reportCells(page)).length)
            .toBe(4);
          for (const [i, row] of (await reportCells(page)).entries()) {
            const at = `${where}, row ${i + 1}`;
            // The title and the path end inside the Report cell, before the State cell starts.
            expect(row.title!, at).toBeLessThanOrEqual(row.cell + 0.5);
            expect(row.title!, at).toBeLessThanOrEqual(row.state + 0.5);
            if (row.path !== null) {
              expect(row.path, at).toBeLessThanOrEqual(row.cell + 0.5);
              expect(row.path, at).toBeLessThanOrEqual(row.state + 0.5);
            }
            // A cut title ends in an ellipsis, carries the whole title as its tooltip, and keeps a readable width.
            expect(row.ellipsis, at).toBe("ellipsis");
            expect(row.tooltip, at).toBe(row.text);
            if (row.cut) expect(row.titleWidth, at).toBeGreaterThanOrEqual(160);
          }
          // Nothing in any column is painted outside its cell.
          expect(await spills(page), where).toEqual([]);
          // The triage columns stay on one line.
          for (const header of ["State", "Priority", "Assignee"])
            for (const height of await heights(page, header))
              expect(height, `${where}, ${header}`).toBeLessThanOrEqual(24);
        }
      }
      // Low priority is one bar of three, the other two faint: it read as two specks.
      const low = page.locator('table:visible [title="Low"] svg rect');
      await expect(low).toHaveCount(3);
      expect(
        await low.evaluateAll((bars) =>
          bars.map((bar) => bar.getAttribute("opacity")),
        ),
      ).toEqual(["1", "0.25", "0.25"]);
    });
  });
}

/** A word with no break in it: the worst case for a column that does not clip. */
const UNBROKEN = "checkout-and-payments-service-for-the-european-storefront";
/** An address can be long only in its domain: its part before the @ stops at 64 characters. */
const MAIL_DOMAIN = `${UNBROKEN}.showbug.test`;

test.describe("the other tables", () => {
  for (const scheme of ["light", "dark"] as const)
    test(`members, invites, deliveries, the audit log and Insights keep long text in its cell (${scheme}) @local`, async ({
      owner,
      db,
    }) => {
      const { page, org, user, dash } = owner;
      await page.emulateMedia({ colorScheme: scheme });
      // A teammate with a long name and address, through the real invite flow, and one still invited.
      const long = await call<{ token: string; user: { email: string } }>(
        "/auth/dev",
        {
          method: "POST",
          body: {
            email: `qa-e2e-maximiliana-alexandrina-${rand()}@${MAIL_DOMAIN}`,
            name: `Maximiliana Alexandrina ${UNBROKEN}`,
          },
        },
      );
      await call(`/orgs/${org.id}/invites`, {
        token: user.token,
        method: "POST",
        body: {
          email: `qa-e2e-invited-maximiliana-${rand()}@${MAIL_DOMAIN}`,
          role: "member",
        },
      });
      const accept = await call<{ token: string }>(`/orgs/${org.id}/invites`, {
        token: user.token,
        method: "POST",
        body: { email: long.user.email, role: "admin" },
      });
      await call(`/invites/${accept.token}/accept`, {
        token: long.token,
        method: "POST",
      });

      // A project with a long name sending to GitHub, which refuses the issue.
      const github = provider("github");
      const project = await createProject(user.token, org.id, UNBROKEN, [
        "https://shop.test",
      ]);
      const base = `/orgs/${org.id}/projects/${project.id}/integrations`;
      const gh = await call<{ id: string }>(
        `/orgs/${org.id}/connections/github/pat`,
        {
          token: user.token,
          method: "POST",
          body: { token: github.credential },
        },
      );
      await call(base, {
        token: user.token,
        method: "POST",
        body: {
          kind: "github",
          connectionId: gh.id,
          repo: `${github.name}/shop`,
        },
      });
      await github.fail(422, 10, null);
      const id = await record(project, {
        url: LONG_PATH,
        userId: UNBROKEN,
        transcript: SAID,
      });
      await expect
        .poll(
          async () =>
            (
              await call<{ deliveries: { lastError: string | null }[] }>(
                `${base}/deliveries`,
                { token: user.token },
              )
            ).deliveries[0]?.lastError ?? null,
        )
        .not.toBeNull();
      await db.adjust(id, {
        title: `${LONG_TITLE} ${UNBROKEN}`,
        env: {
          browser: UNBROKEN,
          os: UNBROKEN,
          page: `/${UNBROKEN}/${UNBROKEN}`,
          release: UNBROKEN,
        },
      });

      const pages: [string, string, string][] = [
        [`${dash}/members`, "table tbody td", "Maximiliana Alexandrina"],
        [
          `${dash}/projects/${project.id}/integrations`,
          "table tbody td",
          "GitHub refused the issue",
        ],
        [`${dash}/settings`, "table tbody td", "Maximiliana Alexandrina"],
        [`${dash}/insights`, "main li, table tbody td", UNBROKEN],
      ];
      for (const [path, boxes, text] of pages) {
        await page.goto(path);
        await expect(page.getByText(text).first()).toBeVisible();
        for (const width of [1024, ...WIDTHS]) {
          await page.setViewportSize({ width, height: 900 });
          expect(await spills(page, boxes), `${path} at ${width} px`).toEqual(
            [],
          );
        }
      }
    });
});
