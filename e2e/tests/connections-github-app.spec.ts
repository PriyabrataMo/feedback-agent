import { createHmac } from "node:crypto";
import type { Page } from "@playwright/test";
import { call, createProject, rand, record, SAID } from "../support/api";
import { act } from "../support/act";
import { API, BASE_URL, GITHUB_APP, SESSION_COOKIE } from "../support/env";
import { expect, test } from "../support/fixtures";
import { provider } from "../support/providers";

const ORIGIN = "https://shop.test";

const connectionsOf = (page: Page) =>
  page.locator("section").filter({
    has: page.getByRole("heading", { name: "Connections", exact: true }),
  });

/** GitHub's own delivery of an App event to the API: the body, signed with the App's webhook secret. */
async function appEvent(
  body: object,
  { event = "installation", secret = GITHUB_APP.webhookSecret } = {},
) {
  const raw = JSON.stringify(body);
  const signature = `sha256=${createHmac("sha256", secret).update(raw).digest("hex")}`;
  return fetch(`${API}/integrations/github/webhook`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-github-event": event,
      "x-hub-signature-256": signature,
    },
    body: raw,
  });
}

test("install the GitHub App: the setup redirect is verified, reports go out with an installation token, and GitHub's webhook marks the connection @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const github = provider("github");
  const installation = String(Number.parseInt(rand(), 16));
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const connections = connectionsOf(page);

  // The browser's trip to github.com/apps/<slug>/installations/new, answered as GitHub does once the person has chosen an
  // account: back to the App's setup URL (the dashboard's callback) with the code, the installation and the state.
  let installUrl: URL | undefined;
  await page.route("https://github.com/apps/**", async (route) => {
    installUrl = new URL(route.request().url());
    const back = new URL(`${BASE_URL}/integrations/callback/github`);
    back.searchParams.set("code", github.installCode(installation));
    back.searchParams.set("installation_id", installation);
    back.searchParams.set("setup_action", "install");
    back.searchParams.set("state", installUrl.searchParams.get("state")!);
    await route.fulfill({ status: 302, headers: { location: back.href } });
  });
  // The callback's redirect is built on the host Next believes it has (`localhost` for the suite's build); see
  // connections-oauth.spec.ts. The signed-in cookie is given to that name too.
  await page.context().addCookies([
    {
      name: SESSION_COOKIE,
      value: user.token,
      url: BASE_URL.replace("127.0.0.1", "localhost"),
    },
  ]);

  await test.step("Install GitHub App goes to GitHub, and the setup redirect makes the connection", async () => {
    await page.goto(`${owner.dash}/settings/integrations`);
    await act.click(page.getByRole("button", { name: "Install GitHub App" }));
    await expect(page).toHaveURL(/\/settings\/integrations\?notice=connected/);
    expect(installUrl?.pathname).toBe(
      `/apps/${GITHUB_APP.slug}/installations/new`,
    );
    await expect(connections).toContainText(`Connected as ${github.name}`);
    await expect(connections).toContainText("GitHub App");
    await expect(connections).not.toContainText("Needs reconnecting");
    const stored = await call<{
      connections: { kind: string; auth: string; account: { name: string } }[];
    }>(`/orgs/${org.id}/connections`, { token: user.token });
    expect(stored.connections).toMatchObject([
      { kind: "github", auth: "app", account: { name: github.name } },
    ]);
  });

  await test.step("a code GitHub refuses makes no second connection", async () => {
    await page.route("https://github.com/apps/**", async (route) => {
      const state = new URL(route.request().url()).searchParams.get("state")!;
      const back = new URL(`${BASE_URL}/integrations/callback/github`);
      back.searchParams.set(
        "code",
        `${github.installCode(installation)}-revoked`,
      );
      back.searchParams.set("installation_id", installation);
      back.searchParams.set("setup_action", "install");
      back.searchParams.set("state", state);
      await route.fulfill({ status: 302, headers: { location: back.href } });
    });
    await page.goto(`${owner.dash}/settings/integrations`);
    const refused = page.waitForResponse(
      (res) => new URL(res.url()).pathname === "/integrations/callback/github",
    );
    await act.click(page.getByRole("button", { name: "Install GitHub App" }));
    expect(await (await refused).headerValue("location")).toContain(
      "notice=provider_refused",
    );
    // The refusal sends the browser on to the organisation's dashboard: let that finish before the next page is opened.
    await expect(page).toHaveURL(new RegExp(`/dashboard/${org.id}$`));
    const stored = await call<{ connections: unknown[] }>(
      `/orgs/${org.id}/connections`,
      { token: user.token },
    );
    expect(stored.connections).toHaveLength(1); // still the one
  });

  await test.step("a project picks a repository of the installation, and a report becomes an issue there", async () => {
    await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
    await act.click(
      page.getByRole("button", { name: "Add GitHub destination" }),
    );
    const add = page.getByRole("dialog", {
      name: "Send reports to GitHub Issues",
    });
    await expect(add.getByLabel("Connection")).toContainText(
      `${github.name} · GitHub App`,
    );
    await act.select(add.getByLabel("Repository"), {
      label: `${github.name}/api`,
    });
    await add.getByRole("button", { name: "Add destination" }).click();
    await expect(add).toBeHidden();

    const id = await record(project, {
      url: `${ORIGIN}/pay`,
      userId: "dana",
      transcript: SAID,
    });
    await expect.poll(async () => (await github.issues()).length).toBe(1);
    expect((await github.issues())[0]!.target).toBe(`${github.name}/api`);
    await page.goto(`${owner.dash}/sessions/${id}`);
    await expect(
      page.getByRole("link", { name: /Open GitHub issue .*#1/ }).first(),
    ).toBeVisible();
    // It went out with an installation token minted for this App, not with anything the person pasted.
    const used = await github.installation(installation);
    expect(used.mints).toBeGreaterThan(0);
    expect(new Set(used.appIds)).toEqual(new Set([GITHUB_APP.id]));
  });

  await test.step("GitHub's webhook: a forged one is refused, a signed one moves the connection", async () => {
    const forged = await appEvent(
      { action: "deleted", installation: { id: Number(installation) } },
      { secret: "not-the-webhook-secret" },
    );
    expect(forged.status).toBe(401);

    await page.goto(`${owner.dash}/settings/integrations`);
    await expect(connections).not.toContainText("Needs reconnecting"); // the forgery changed nothing

    const unrelated = await appEvent(
      { action: "created", repository: { id: 1 } },
      { event: "push" },
    );
    expect(unrelated.status).toBe(204);

    const suspended = await appEvent({
      action: "suspend",
      installation: { id: Number(installation) },
    });
    expect(suspended.status).toBe(204);
    await page.reload();
    await expect(connections).toContainText("Needs reconnecting");
    await expect(connections).toContainText("The GitHub App was suspended");

    expect(
      (
        await appEvent({
          action: "unsuspend",
          installation: { id: Number(installation) },
        })
      ).status,
    ).toBe(204);
    await page.reload();
    await expect(connections).toContainText("Connected");
    await expect(connections).not.toContainText("Needs reconnecting");

    await appEvent({
      action: "deleted",
      installation: { id: Number(installation) },
    });
    await page.reload();
    await expect(connections).toContainText("Needs reconnecting");
    await expect(connections).toContainText("The GitHub App was uninstalled");
  });
});
