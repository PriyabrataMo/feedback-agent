import type { Page } from "@playwright/test";
import { call, createProject } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";
import { expectChips, watchCard } from "../support/pickers";
import { provider } from "../support/providers";

/**
 * Every state of the GitHub repository and label pickers: loading, a list that failed and is tried again, no search
 * match, a repository with no labels, keyboard use of the labels, and a card that shows its stored values at once
 * while the lists are still loading. The fake GitHub holds or fails its lists on cue, so nothing here waits on time.
 */

const ORIGIN = "https://shop.test";

async function addGitHub(
  page: Page,
  dash: string,
  projectId: string,
  token: string,
) {
  await page.goto(`${dash}/projects/${projectId}/integrations`);
  await act.click(page.getByRole("button", { name: "Add GitHub destination" }));
  const add = page.getByRole("dialog", {
    name: "Send reports to GitHub Issues",
  });
  await act.fill(add.getByLabel("Token"), token);
  await add.getByRole("button", { name: "Connect", exact: true }).click();
  return {
    add,
    repo: add.getByLabel("Repository"),
    labels: add.getByLabel("Labels (optional)"),
  };
}

test("GitHub picker: loading, no match, a repository without labels, labels by keyboard @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const github = provider("github", "bare-");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  await github.hold(true, "repos");
  const { add, repo, labels } = await addGitHub(
    page,
    owner.dash,
    project.id,
    github.credential,
  );
  const list = page.getByRole("listbox");

  await test.step("while the repositories load, the picker says so and labels wait for a repository", async () => {
    await expect(repo).toHaveText("Loading repositories…");
    await expect(labels).toBeDisabled();
    await act.click(repo);
    await expect(list).toContainText("Loading…");
    await expect(list.getByRole("option")).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(list).toBeHidden();
    await expect(add).toBeVisible();
    await github.hold(false, "repos");
    await expect(repo).toHaveText("Choose a repository");
  });

  await test.step("a search that matches nothing says so", async () => {
    await act.click(repo);
    await page
      .getByRole("combobox", { name: "Search repositories" })
      .fill("nothing-like-this");
    await expect(list.getByRole("option")).toHaveCount(0);
    await expect(list).toContainText("No repository matches.");
    await page.keyboard.press("Escape");
    await expect(list).toBeHidden();
  });

  await test.step("a repository's labels load on their own, and none is said plainly", async () => {
    await github.hold(true, "labels");
    await act.pick(repo, `${github.name}/bare`);
    await expect(repo).toHaveText(`${github.name}/bare`); // the choice stays while its labels load
    await expect(labels).toHaveText("Loading labels…");
    await github.hold(false, "labels");
    await expect(labels).toHaveText("None in this repository");
    await act.click(labels);
    await expect(list).toContainText("This repository has no labels.");
    await page.keyboard.press("Escape");
    await expect(list).toBeHidden();
  });

  await test.step("labels by keyboard: open, search, tick, keep going, close", async () => {
    await act.pick(repo, `${github.name}/shop`);
    await expect(labels).toHaveText("No labels");
    await labels.focus();
    await page.keyboard.press("Enter");
    const search = page.getByRole("combobox", { name: "Search labels" });
    await expect(search).toBeFocused();
    await page.keyboard.type("ux");
    await page.keyboard.press("Enter");
    await expect(list).toBeVisible(); // a multiple choice stays open
    await expect(
      list.getByRole("option", { name: "ux", exact: true }),
    ).toHaveAttribute("aria-checked", "true");
    await search.fill("");
    await page.keyboard.press("Home");
    await page.keyboard.press("Enter"); // the first label: bug
    await expectChips(add, ["ux", "bug"]);
    await page.keyboard.press("Enter"); // again: unticked
    await expectChips(add, ["ux"]);
    await page.keyboard.press("Escape");
    await expect(list).toBeHidden();
    await expect(labels).toBeFocused();
    await expect(labels).toHaveText("1 chosen");
  });

  await add.getByRole("button", { name: "Add destination" }).click();
  await expect(add).toBeHidden();
});

test("GitHub picker: a list that fails says so, and Try again reads it again @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const github = provider("github");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  await github.failList("repos", 502);
  const { add, repo, labels } = await addGitHub(
    page,
    owner.dash,
    project.id,
    github.credential,
  );
  const alert = add.getByRole("alert");

  await expect(alert).toContainText("Could not load the repositories");
  await expect(repo).toHaveText("Could not load repositories");
  await act.click(alert.getByRole("button", { name: "Try again" }));
  await expect(alert).toBeHidden();
  await expect(repo).toHaveText("Choose a repository");

  await github.failList("labels", 502);
  await act.pick(repo, `${github.name}/shop`);
  await expect(alert).toContainText("Could not load the labels");
  await expect(repo).toHaveText(`${github.name}/shop`); // a failed label list leaves the repository alone
  await act.click(alert.getByRole("button", { name: "Try again" }));
  await expect(alert).toBeHidden();
  await act.pick(labels, "bug");
  await expectChips(add, ["bug"]);
});

test("GitHub card: the stored repository and labels show at once while the lists load @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const github = provider("github");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const gh = await call<{ id: string }>(
    `/orgs/${org.id}/connections/github/pat`,
    { token: user.token, method: "POST", body: { token: github.credential } },
  );
  await call(`/orgs/${org.id}/projects/${project.id}/integrations`, {
    token: user.token,
    method: "POST",
    body: {
      kind: "github",
      connectionId: gh.id,
      repo: `${github.name}/shop`,
      labels: ["showbug", "ux"],
    },
  });
  await github.hold(true, "repos");
  await github.hold(true, "labels");
  const watch = await watchCard(page, "github");
  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  const card = page.locator('[data-destination="github"]');

  // Nothing flickers to "Loading" or empties: what is stored is shown before the lists come.
  await expect(card.getByLabel("Repository")).toHaveText(`${github.name}/shop`);
  await expect(card.getByLabel("Labels (optional)")).toHaveText("2 chosen");
  await expectChips(card, ["showbug", "ux"]);
  const save = card.getByRole("button", { name: "Save" });
  await expect(save).toBeDisabled();
  // From the first paint to now (and the lists are still held) the card showed exactly one thing.
  expect(await watch.seen()).toEqual([
    `${github.name}/shop | 2 chosen || showbug, ux`,
  ]);

  await github.hold(false, "repos");
  await github.hold(false, "labels");
  await act.pick(card.getByLabel("Labels (optional)"), "bug");
  await expect(save).toBeEnabled();
  await save.click();
  await expect(
    card.getByRole("status").filter({ hasText: "Saved" }),
  ).toBeVisible();
  await expect(save).toBeDisabled();
  await expectChips(card, ["showbug", "ux", "bug"]);
});
