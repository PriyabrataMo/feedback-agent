import type { Page } from "@playwright/test";
import { addMember, call, createProject, record, SAID } from "../support/api";
import { act } from "../support/act";
import { expectAccessible } from "../support/axe";
import { expect, test } from "../support/fixtures";
import { provider } from "../support/providers";

// The org home's getting-started checklist: a new owner goes from an empty organisation to a report in Linear,
// and each step ticks itself off from what the API says, the waiting ones without a reload.

const checklist = (page: Page) =>
  page.getByRole("region", {
    name: /Get your first report into Linear or GitHub|You’re set up/,
  });

const step = (page: Page, title: string) =>
  checklist(page)
    .getByRole("listitem")
    .filter({ has: page.getByRole("heading", { name: title }) });

/** Record a report on the customer's page, as the widget spec does. */
async function report(reporter: Page, origin: string) {
  await reporter.goto(origin);
  await reporter.getByRole("button", { name: "Report a problem" }).click();
  const firstChunk = reporter.waitForRequest(
    (req) => req.url().includes("/upload-url"),
    { timeout: 30_000 },
  );
  await reporter.getByRole("button", { name: "Start recording" }).click();
  await reporter.getByRole("button", { name: "Pay now" }).click();
  await firstChunk;
  await reporter.getByRole("button", { name: "Done" }).click();
  await expect(
    reporter
      .getByRole("status")
      .filter({ hasText: "Thanks, your report was sent" }),
  ).toBeVisible();
}

test("a new owner follows the checklist from an empty organisation to a Linear issue @local", async ({
  owner,
  reporter,
  site,
}) => {
  test.setTimeout(120_000);
  const { page, org, user } = owner;
  const linear = provider("linear");

  await test.step("an empty organisation starts at step 1, with no second empty state", async () => {
    await page.goto(owner.dash);
    await expect(checklist(page)).toContainText("0 of 4 steps done");
    await expect(step(page, "Create a project")).toHaveAttribute(
      "aria-current",
      "step",
    );
    await expect(
      page.getByRole("heading", { name: "Create your first project" }),
    ).toHaveCount(0);
    await expectAccessible(page, "the setup checklist");
  });

  let projectId = "";
  await test.step("create the project from the checklist", async () => {
    await act.click(
      step(page, "Create a project").getByRole("button", {
        name: "New project",
      }),
    );
    const dialog = page.getByRole("dialog", { name: "New project" });
    await dialog.getByLabel("Name").fill("Acme");
    await dialog.getByLabel("Allowed origins").fill(site.origin);
    await dialog.getByRole("button", { name: "Create project" }).click();
    await expect(page).toHaveURL(/\/projects\/prj_/);
    projectId = page.url().split("/projects/")[1]!;
    // The project page waits for the first report too.
    await expect(page.getByText("Waiting for the first report.")).toBeVisible();
  });

  await test.step("step 2 hands over the snippet with this project's key, and waits", async () => {
    const { keys } = await call(`/orgs/${org.id}/projects/${projectId}/keys`, {
      token: user.token,
    });
    site.key = keys[0].publicKey;
    await page.goto(owner.dash);
    await expect(checklist(page)).toContainText("1 of 4 steps done");
    const snippet = step(page, "Add the snippet to your site");
    await expect(snippet).toHaveAttribute("aria-current", "step");
    await expect(snippet.locator("pre")).toContainText(
      `data-key="${site.key}"`,
    );
    await expect(snippet).toContainText(
      `Reports are accepted from ${site.origin}`,
    );
    await expect(snippet).toContainText("Waiting for your site.");
  });

  await test.step("a report from the site ticks steps 2 and 3 with no reload", async () => {
    await report(reporter, site.origin);
    await expect(checklist(page)).toContainText("3 of 4 steps done", {
      timeout: 20_000,
    });
    const { sessions } = await call(`/orgs/${org.id}/sessions`, {
      token: user.token,
    });
    expect(sessions).toHaveLength(1);
    await expect(
      step(page, "Send a test report").getByRole("link", {
        name: "Watch your first report",
      }),
    ).toHaveAttribute("href", `${owner.dash}/sessions/${sessions[0].id}`);
  });

  await test.step("step 4 leads to the project's integrations, where Linear is connected", async () => {
    await act.click(
      step(page, "Send reports to Linear or GitHub").getByRole("link", {
        name: "Connect Linear or GitHub",
      }),
    );
    await expect(page).toHaveURL(
      `${owner.dash}/projects/${projectId}/integrations`,
    );
    await act.click(
      page.getByRole("button", { name: "Add Linear destination" }),
    );
    const add = page.getByRole("dialog", { name: "Send reports to Linear" });
    await add.getByLabel("API key").fill(linear.credential);
    await add.getByRole("button", { name: "Connect", exact: true }).click();
    await act.select(add.getByLabel("Team"), { label: "Engineering" });
    await add.getByRole("button", { name: "Add destination" }).click();
    await expect(add).toBeHidden();
  });

  await test.step("the checklist says it is done, and the next report becomes an issue", async () => {
    await page.goto(owner.dash);
    await expect(
      page.getByRole("heading", { name: "You’re set up" }),
    ).toBeVisible();
    await expect(checklist(page)).toContainText(
      "Reports from Acme now become Linear issues.",
    );
    await record(
      {
        id: projectId,
        name: "Acme",
        origins: [site.origin],
        publicKey: site.key,
      },
      { transcript: SAID },
    );
    await expect.poll(async () => (await linear.issues()).length).toBe(1);
    // The issue's link reaches the session a moment after the issue itself.
    await expect(async () => {
      await page.reload();
      await expect(
        checklist(page).getByRole("link", { name: "Open the first issue" }),
      ).toHaveAttribute("href", /^https:\/\/linear\.test\//, {
        timeout: 5_000,
      });
    }).toPass({ timeout: 30_000 });
  });

  await test.step("dismissed, it stays gone", async () => {
    await checklist(page).getByRole("button", { name: "Dismiss" }).click();
    await expect(checklist(page)).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole("heading", { name: "Acme" })).toBeVisible();
    await expect(checklist(page)).toHaveCount(0);
  });
});

test("hiding the checklist brings back the empty state, and a member never sees it @local", async ({
  owner,
  as,
}) => {
  const { page, org, user } = owner;
  await page.goto(owner.dash);
  await act.click(
    checklist(page).getByRole("button", { name: "Hide the setup checklist" }),
  );
  await expect(checklist(page)).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Create your first project" }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Create your first project" }),
  ).toBeVisible();
  await expect(checklist(page)).toHaveCount(0);

  await createProject(user.token, org.id, "Shop", ["https://shop.test"]);
  const member = await addMember(user, org.id, "member");
  const theirs = await as(member);
  await theirs.goto(owner.dash);
  await expect(theirs.getByRole("heading", { name: "Shop" })).toBeVisible();
  await expect(checklist(theirs)).toHaveCount(0);
});

test("the sessions list with no reports points at the snippet @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const project = await createProject(user.token, org.id, "Shop", [
    "https://shop.test",
  ]);
  await page.goto(`${owner.dash}/sessions`);
  await expect(
    page.getByRole("heading", { name: "No sessions yet" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Get the snippet" }),
  ).toHaveAttribute("href", `${owner.dash}/projects/${project.id}#install`);
  await page.getByRole("link", { name: "Get the snippet" }).click();
  await expect(
    page.getByRole("heading", { name: "Install", exact: true }),
  ).toBeInViewport();
});
