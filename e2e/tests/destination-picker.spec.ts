import type { Page } from "@playwright/test";
import { call, createProject } from "../support/api";
import { act } from "../support/act";
import { expectAccessible } from "../support/axe";
import { expect, test } from "../support/fixtures";
import { expectChips } from "../support/pickers";
import { provider } from "../support/providers";

const ORIGIN = "https://shop.test";

const destinationsOf = (page: Page) =>
  page.locator("section").filter({
    has: page.getByRole("heading", { name: "Destinations", exact: true }),
  });

test("GitHub: search hundreds of repositories, pick labels as chips, change repository, save and reopen @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const github = provider("github", "many-");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  await act.click(page.getByRole("button", { name: "Add GitHub destination" }));
  const add = page.getByRole("dialog", {
    name: "Send reports to GitHub Issues",
  });
  await act.fill(add.getByLabel("Token"), github.credential);
  await add.getByRole("button", { name: "Connect", exact: true }).click();
  const repo = add.getByLabel("Repository");
  const labels = add.getByLabel("Labels (optional)");

  await test.step("every repository the token can push to, past the first page, sorted, searchable", async () => {
    await expect(repo).toContainText("Choose a repository");
    await act.click(repo);
    const list = page.getByRole("listbox");
    const options = list.getByRole("option");
    await expect(options).toHaveCount(152); // shop, api and 150 lib-NNN; not the read-only one
    await expect(options.first()).toHaveText(`${github.name}/api`);
    await expect(
      list.getByRole("option", { name: `${github.name}/zz-readonly` }),
    ).toHaveCount(0);
    await page
      .getByRole("combobox", { name: "Search repositories" })
      .fill("lib-149");
    await expect(options).toHaveCount(1);
    await options.first().click();
    await expect(list).toBeHidden();
    await expect(repo).toHaveText(`${github.name}/lib-149`);
    await expect(add).toBeVisible(); // choosing did not close the dialog
    // Opened again, the list starts on the chosen repository, far down it, not at the top.
    await act.click(repo);
    const chosen = list.getByRole("option", {
      name: `${github.name}/lib-149`,
    });
    await expect(chosen).toHaveAttribute("aria-selected", "true");
    await expect(chosen).toBeInViewport();
    await page.keyboard.press("Escape");
    await expect(list).toBeHidden();
  });

  await test.step("one label, then a second: each is a chip, and the list stays open until it is closed", async () => {
    await act.click(labels);
    const list = page.getByRole("listbox");
    await list.getByRole("option", { name: "bug", exact: true }).click();
    await expect(list).toBeVisible();
    await expect(
      list.getByRole("option", { name: "bug", exact: true }),
    ).toHaveAttribute("aria-checked", "true");
    await expectChips(add, ["bug"]);
    await list.getByRole("option", { name: "ux", exact: true }).click();
    await expectChips(add, ["bug", "ux"]);
    await page.keyboard.press("Escape");
    await expect(list).toBeHidden();
    await expect(add).toBeVisible();
    await add.getByRole("button", { name: "Remove bug" }).click();
    await expectChips(add, ["ux"]);
  });

  await test.step("another repository keeps the choice and starts its labels afresh", async () => {
    await act.pick(repo, `${github.name}/shop`);
    await expect(repo).toHaveText(`${github.name}/shop`);
    await expectChips(add, []);
    await act.pick(labels, "showbug", "needs-triage");
    await expectChips(add, ["showbug", "needs-triage"]);
    await add.getByRole("button", { name: "Add destination" }).click();
    await expect(add).toBeHidden();
  });

  const card = destinationsOf(page);
  await test.step("the card shows what was saved, and Save waits for a change", async () => {
    await expect(card).toContainText("Active");
    await expect(card.getByLabel("Repository")).toHaveText(
      `${github.name}/shop`,
    );
    await expectChips(card, ["showbug", "needs-triage"]);
    await expect(card.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  await test.step("a change is saved, said so, and the form shows the stored values", async () => {
    await act.click(card.getByRole("button", { name: "Remove needs-triage" }));
    const save = card.getByRole("button", { name: "Save" });
    await expect(save).toBeEnabled();
    // Put the label back: nothing differs from what is stored, so there is nothing to save.
    await act.pick(card.getByLabel("Labels (optional)"), "needs-triage");
    await expect(save).toBeDisabled();
    await card.getByRole("button", { name: "Remove needs-triage" }).click();
    await save.click();
    await expect(
      card.getByRole("status").filter({ hasText: "Saved" }),
    ).toBeVisible();
    await expect(save).toBeDisabled();
    await expectChips(card, ["showbug"]);
    const { destinations } = await call<{
      destinations: { config: { repo: string; labels: string[] } }[];
    }>(`/orgs/${org.id}/projects/${project.id}/integrations`, {
      token: user.token,
    });
    expect(destinations[0].config).toMatchObject({
      repo: `${github.name}/shop`,
      labels: ["showbug"],
    });
  });

  await test.step("by keyboard alone: open, search, choose, save", async () => {
    const picker = card.getByLabel("Repository");
    await picker.focus();
    await page.keyboard.press("Enter");
    const search = page.getByRole("combobox", { name: "Search repositories" });
    await expect(search).toBeFocused();
    await page.keyboard.type("/api");
    await page.keyboard.press("Enter");
    await expect(page.getByRole("listbox")).toBeHidden();
    await expect(picker).toHaveText(`${github.name}/api`);
    await expect(picker).toBeFocused(); // focus goes back to the picker
    await expectChips(card, []);
    await card.getByRole("button", { name: "Save" }).click();
    await expect(
      card.getByRole("status").filter({ hasText: "Saved" }),
    ).toBeVisible();
  });

  await test.step("reopened, it shows what was stored", async () => {
    await page.reload();
    await expect(card.getByLabel("Repository")).toHaveText(
      `${github.name}/api`,
    );
    await expectChips(card, []);
    await expect(card.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  await test.step("axe is clean with a picker open", async () => {
    await act.click(card.getByLabel("Labels (optional)"));
    await expect(page.getByRole("listbox")).toBeVisible();
    await expectAccessible(page, "integrations with the label picker open");
    await page.keyboard.press("Escape");
  });
});

test("GitHub: a token that can push to no repository says so @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const github = provider("github", "noaccess-");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  await act.click(page.getByRole("button", { name: "Add GitHub destination" }));
  const add = page.getByRole("dialog", {
    name: "Send reports to GitHub Issues",
  });
  await act.fill(add.getByLabel("Token"), github.credential);
  await add.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(add).toContainText(
    "This token cannot open issues in any repository",
  );
  await expect(add.getByLabel("Repository")).toBeDisabled();
});

test("Linear: team, labels and project are searchable pickers, saved from the card @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const linear = provider("linear");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  await act.click(page.getByRole("button", { name: "Add Linear destination" }));
  const add = page.getByRole("dialog", { name: "Send reports to Linear" });
  await act.fill(add.getByLabel("API key"), linear.credential);
  await add.getByRole("button", { name: "Connect", exact: true }).click();

  await act.pick(add.getByLabel("Team"), "Engineering");
  await expect(add.getByLabel("Team")).toHaveText("Engineering");
  await act.pick(add.getByLabel("Labels (optional)"), "Bug", "UX");
  await expectChips(add, ["Bug", "UX"]);
  await act.pick(add.getByLabel("Linear project (optional)"), "Web app");
  await add.getByRole("button", { name: "Add destination" }).click();
  await expect(add).toBeHidden();

  const card = destinationsOf(page);
  await expect(card.getByLabel("Team")).toHaveText("Engineering");
  await expect(card.getByLabel("Linear project (optional)")).toHaveText(
    "Web app",
  );
  await expectChips(card, ["Bug", "UX"]);
  const save = card.getByRole("button", { name: "Save" });
  await expect(save).toBeDisabled();

  // Another team starts labels and project afresh.
  await act.pick(card.getByLabel("Team"), "Operations");
  await expectChips(card, []);
  await expect(card.getByLabel("Linear project (optional)")).toHaveText("None");
  await save.click();
  await expect(
    card.getByRole("status").filter({ hasText: "Saved" }),
  ).toBeVisible();
  await expect(save).toBeDisabled();
  await page.reload();
  await expect(card.getByLabel("Team")).toHaveText("Operations");
});

test("Check access says what it checked, and Send test issue opens a real issue and closes it @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const github = provider("github");
  const linear = provider("linear");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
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
      labels: ["showbug"],
    },
  });
  const lin = await call<{ id: string }>(
    `/orgs/${org.id}/connections/linear/api-key`,
    { token: user.token, method: "POST", body: { apiKey: linear.credential } },
  );
  await call(base, {
    token: user.token,
    method: "POST",
    body: {
      kind: "linear",
      connectionId: lin.id,
      teamId: "team-eng",
      teamName: "Engineering",
      labelIds: ["lab-bug"],
    },
  });

  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  const cards = destinationsOf(page).locator("[data-destination]");
  const ghCard = cards.filter({ hasText: "GitHub Issues" });
  const linCard = cards.filter({ hasText: "Linear" });

  await test.step("Check access: the result names the repository and says when issues are made", async () => {
    await act.click(ghCard.getByRole("button", { name: "Check access" }));
    await expect(ghCard.getByRole("status").first()).toContainText(
      `Can reach ${github.name}/shop. Issues are created when a report ends.`,
    );
    expect(await github.issues()).toHaveLength(0); // a check makes no issue
    await act.click(linCard.getByRole("button", { name: "Check access" }));
    await expect(linCard.getByRole("status").first()).toContainText(
      "Can reach the Engineering team. Issues are created when a report ends.",
    );
  });

  await test.step("GitHub: a test issue with the destination's labels, closed, linked from the log", async () => {
    await act.click(ghCard.getByRole("button", { name: "Send test issue" }));
    await expect(
      ghCard.getByRole("link", { name: `${github.name}/shop#1` }),
    ).toHaveAttribute(
      "href",
      `https://github.test/${github.name}/shop/issues/1`,
    );
    await expect(ghCard).toContainText("created and closed");
    const [issue] = await github.issues();
    expect(issue).toMatchObject({
      title: "Showbug test issue",
      labels: ["showbug"],
      target: `${github.name}/shop`,
      closed: true,
    });
    const row = page
      .getByRole("row")
      .filter({ hasText: `${github.name}/shop#1` });
    await expect(row).toContainText("Test issue");
    await expect(row).toContainText("Delivered");
  });

  await test.step("Linear: a test issue in the team with its labels, archived", async () => {
    await act.click(linCard.getByRole("button", { name: "Send test issue" }));
    await expect(linCard.getByRole("link", { name: "ENG-1" })).toBeVisible();
    await expect(linCard).toContainText("created and archived");
    const [issue] = await linear.issues();
    expect(issue).toMatchObject({
      title: "Showbug test issue",
      labels: ["lab-bug"],
      target: "team-eng",
      closed: true,
    });
    await expect(
      page.getByRole("row").filter({ hasText: "ENG-1" }),
    ).toContainText("Test issue");
  });
});
