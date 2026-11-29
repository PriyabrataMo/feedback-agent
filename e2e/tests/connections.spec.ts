import { call, createProject, record, SAID } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";
import { provider } from "../support/providers";

const ORIGIN = "https://shop.test";

/** The panel on the project's Integrations page that lists its destinations. */
const destinationsOf = (page: import("@playwright/test").Page) =>
  page.locator("section").filter({
    has: page.getByRole("heading", { name: "Destinations", exact: true }),
  });

/** The panel on the organisation's Integrations page that lists its connections. */
const connectionsOf = (page: import("@playwright/test").Page) =>
  page.locator("section").filter({
    has: page.getByRole("heading", { name: "Connections", exact: true }),
  });

test("connect Linear once, send two projects through it, deliver, retry and disconnect @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const linear = provider("linear");
  const shop = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const docs = await createProject(user.token, org.id, "Docs site", [ORIGIN]);
  const connections = connectionsOf(page);

  await test.step("a key the provider refuses is reported and makes nothing", async () => {
    await page.goto(`${owner.dash}/settings/integrations`);
    await expect(page.getByText("Nothing connected yet.")).toBeVisible();
    // The stack has a Linear OAuth app (playwright.config.ts), so the key is the second way in: "Use an API key".
    await act.click(page.getByRole("button", { name: "Use an API key" }));
    const dialog = page.getByRole("dialog", {
      name: "Connect Linear with an API key",
    });
    await act.fill(dialog.getByLabel("API key"), linear.revoked);
    await dialog.getByRole("button", { name: "Connect", exact: true }).click();
    await expect(dialog.getByRole("alert")).toContainText(
      "The provider refused those credentials.",
    );
    expect(
      (await call(`/orgs/${org.id}/connections`, { token: user.token }))
        .connections,
    ).toHaveLength(0);
  });

  await test.step("connected once for the whole organisation, and tested", async () => {
    const dialog = page.getByRole("dialog", {
      name: "Connect Linear with an API key",
    });
    await dialog.getByLabel("API key").fill(linear.credential);
    await dialog.getByRole("button", { name: "Connect", exact: true }).click();
    await expect(dialog).toBeHidden();
    await expect(connections).toContainText(`Connected as ${linear.name}`);
    await expect(connections).toContainText("API key");
    await expect(connections).toContainText(
      "No project sends reports through it yet.",
    );
    await expect(connections.getByRole("status")).toContainText(
      "Not tested yet.",
    );

    await connections.getByRole("button", { name: "Test connection" }).click();
    await expect(connections.getByRole("status")).toContainText(
      "Last test passed",
    );
    await page.reload(); // the answer is kept, not just shown
    await expect(connections.getByRole("status")).toContainText(
      "Last test passed",
    );
  });

  for (const project of [shop, docs]) {
    await test.step(`${project.name} picks the connection and a team`, async () => {
      await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
      await expect(page.getByText("Nothing connected yet.")).toBeVisible();
      await act.click(
        page.getByRole("button", { name: "Add Linear destination" }),
      );
      const add = page.getByRole("dialog", { name: "Send reports to Linear" });
      await expect(add.getByLabel("Connection")).toContainText(
        `${linear.name} · API key`,
      );
      await expect(
        add.getByRole("button", { name: "Add destination" }),
      ).toBeDisabled(); // nothing chosen yet: no half-made destination
      await act.select(add.getByLabel("Team"), { label: "Engineering" });
      await add.getByRole("button", { name: "Add destination" }).click();
      await expect(add).toBeHidden();
      const card = destinationsOf(page);
      await expect(card).toContainText("Active");
      await expect(card).toContainText(`Sends through ${linear.name}`);
    });
  }

  await test.step("the connection says who uses it", async () => {
    await page.goto(`${owner.dash}/settings/integrations`);
    await expect(connections).toContainText("Used by");
    await expect(connections.getByRole("link", { name: "Shop" })).toBeVisible();
    await expect(
      connections.getByRole("link", { name: "Docs site" }),
    ).toBeVisible();
  });

  let first = "";
  await test.step("a finished report becomes an issue, linked from the session", async () => {
    first = await record(shop, {
      url: `${ORIGIN}/pay`,
      userId: "dana",
      transcript: [
        { role: "user", text: "The pay button does nothing", at: 800 },
      ],
    });
    await expect.poll(async () => (await linear.issues()).length).toBe(1);
    const [issue] = await linear.issues();
    expect(issue.body).toContain(`${ORIGIN}/pay`);
    expect(issue.target).toBe("team-eng");

    await page.goto(`${owner.dash}/sessions/${first}`);
    await expect(
      page.getByRole("link", { name: /Open Linear issue ENG-1/ }).first(),
    ).toHaveAttribute("href", `https://linear.test/${linear.name}/issue/ENG-1`);
  });

  await test.step("a destination's test is kept on its card", async () => {
    await page.goto(`${owner.dash}/projects/${shop.id}/integrations`);
    const card = destinationsOf(page);
    await act.click(card.getByRole("button", { name: "Test connection" }));
    await expect(card.getByRole("status")).toContainText("Last test passed");
    const delivered = page.getByRole("row").filter({ hasText: "ENG-1" });
    await expect(delivered).toContainText("Delivered");
    await expect(delivered).toContainText("Linear");
  });

  await test.step("a failed delivery says why on the session, and Retry sends it", async () => {
    await linear.fail(422, 3);
    const second = await record(shop, {
      url: `${ORIGIN}/refund`,
      transcript: SAID,
    });
    await expect
      .poll(
        async () =>
          (
            await call(`/orgs/${org.id}/sessions/${second}`, {
              token: user.token,
            })
          ).ticketStatus,
        { timeout: 30_000 },
      )
      .toBe("failed");

    await page.goto(`${owner.dash}/sessions/${second}`);
    const failed = page
      .getByRole("alert")
      .filter({ hasText: "The ticket could not be created" });
    await expect(failed).toContainText("HTTP 422");
    await act.click(failed.getByRole("button", { name: "Retry ticket" }));
    await expect(page.getByText(/Queued for 1 destination/)).toBeVisible();
    await expect.poll(async () => (await linear.issues()).length).toBe(2);
    await expect(
      page.getByRole("link", { name: /Open Linear issue ENG-2/ }).first(),
    ).toBeVisible();
  });

  await test.step("disconnecting removes it from every project", async () => {
    await page.goto(`${owner.dash}/settings/integrations`);
    await act.click(connections.getByRole("button", { name: "Disconnect" }));
    const confirm = page.getByRole("dialog", {
      name: `Disconnect Linear (${linear.name})?`,
    });
    await expect(confirm).toContainText("Shop");
    await expect(confirm).toContainText("Docs site");
    await confirm.getByRole("button", { name: "Disconnect" }).click();
    await expect(page.getByText("Nothing connected yet.")).toBeVisible();

    for (const project of [shop, docs]) {
      await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
      await expect(page.getByText("Nothing connected yet.")).toBeVisible();
    }
    const third = await record(shop, {
      url: `${ORIGIN}/after`,
      transcript: SAID,
    });
    await expect
      .poll(
        async () =>
          (
            await call(`/orgs/${org.id}/sessions/${third}`, {
              token: user.token,
            })
          ).ticketStatus,
      )
      .toBe("skipped");
    expect(await linear.issues()).toHaveLength(2); // nothing more was sent
  });
});

test("connect GitHub from a project's page, pick a repository and labels, and send to it @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const github = provider("github");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);

  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  await act.click(page.getByRole("button", { name: "Add GitHub destination" }));
  const add = page.getByRole("dialog", {
    name: "Send reports to GitHub Issues",
  });

  await test.step("with no connection yet, one is made right there", async () => {
    await expect(add.getByLabel("Connection")).toContainText("Connect GitHub…");
    await act.fill(add.getByLabel("Token"), github.credential);
    await add.getByRole("button", { name: "Connect", exact: true }).click();
    await expect(add.getByLabel("Connection")).toContainText(
      `${github.name} · Token`,
    );
  });

  await test.step("a repository and a label, then it is added", async () => {
    await act.select(add.getByLabel("Repository"), {
      label: `${github.name}/shop`,
    });
    await expect(add.getByLabel("Labels (optional)")).toContainText("showbug");
    await add.getByLabel("Labels (optional)").selectOption("showbug");
    await add.getByRole("button", { name: "Add destination" }).click();
    await expect(add).toBeHidden();
    await expect(destinationsOf(page)).toContainText("Active");
  });

  await test.step("a report is opened as an issue in that repository, with the label", async () => {
    const id = await record(project, {
      url: `${ORIGIN}/pay`,
      userId: "dana",
      transcript: SAID,
    });
    await expect.poll(async () => (await github.issues()).length).toBe(1);
    const [issue] = await github.issues();
    expect(issue.target).toBe(`${github.name}/shop`);
    expect(issue.labels).toEqual(["showbug"]);
    await page.goto(`${owner.dash}/sessions/${id}`);
    await expect(
      page.getByRole("link", { name: /Open GitHub issue .*#1/ }).first(),
    ).toHaveAttribute(
      "href",
      `https://github.test/${github.name}/shop/issues/1`,
    );
  });
});

test("a session lists every issue it made, and one that ended before anything was connected can be sent @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const linear = provider("linear");
  const github = provider("github");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const early = await record(project, {
    url: `${ORIGIN}/early`,
    transcript: SAID,
  });

  await test.step("the session shows that nothing was connected, and offers to send it", async () => {
    await page.goto(`${owner.dash}/sessions/${early}`);
    await page.getByRole("tab", { name: "Details" }).click();
    await expect(
      page.getByText("No issue tracker is connected to this project."),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Send to connected trackers" }),
    ).toBeVisible();
    await act.click(
      page.getByRole("button", { name: "Send to connected trackers" }),
    );
    await expect(
      page.getByText(/There is nothing to send it to/),
    ).toBeVisible();
  });

  await test.step("Linear and GitHub are connected through the project's page", async () => {
    await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
    await act.click(
      page.getByRole("button", { name: "Add Linear destination" }),
    );
    const lin = page.getByRole("dialog", { name: "Send reports to Linear" });
    await act.fill(lin.getByLabel("API key"), linear.credential);
    await lin.getByRole("button", { name: "Connect", exact: true }).click();
    await act.select(lin.getByLabel("Team"), { label: "Operations" });
    await lin.getByRole("button", { name: "Add destination" }).click();
    await expect(lin).toBeHidden();

    await act.click(
      page.getByRole("button", { name: "Add GitHub destination" }),
    );
    const gh = page.getByRole("dialog", {
      name: "Send reports to GitHub Issues",
    });
    await act.fill(gh.getByLabel("Token"), github.credential);
    await gh.getByRole("button", { name: "Connect", exact: true }).click();
    await act.select(gh.getByLabel("Repository"), {
      label: `${github.name}/api`,
    });
    await gh.getByRole("button", { name: "Add destination" }).click();
    await expect(gh).toBeHidden();
    await expect(destinationsOf(page).getByText("Active")).toHaveCount(2);
  });

  await test.step("the earlier session is sent to both, once, however often it is asked", async () => {
    await page.goto(`${owner.dash}/sessions/${early}`);
    await page.getByRole("tab", { name: "Details" }).click();
    // GitHub answers only once the page has shown Linear's issue: the first tracker is done, the second is not.
    await github.hold(true);
    try {
      await act.click(
        page.getByRole("button", { name: "Send to connected trackers" }),
      );
      await expect(page.getByText(/Queued for 2 destinations/)).toBeVisible();
      await expect.poll(async () => (await linear.issues()).length).toBe(1);
      expect((await linear.issues())[0].target).toBe("team-ops");
      await expect(
        page.getByRole("link", { name: /Open Linear issue OPS-1/ }).first(),
      ).toBeVisible();
      expect(await github.issues()).toHaveLength(0);
    } finally {
      await github.hold(false);
    }
    await expect.poll(async () => (await github.issues()).length).toBe(1);

    // The page keeps looking while a tracker is still on its way, so the second issue appears without a reload.
    await expect(
      page.getByRole("link", { name: /Open GitHub issue .*#1/ }).first(),
    ).toBeVisible({ timeout: 15_000 });
    await expect(
      page.getByRole("link", { name: /Open Linear issue OPS-1/ }).first(),
    ).toBeVisible();
    await page.reload();
    await page.getByRole("tab", { name: "Details" }).click();
    await expect(
      page.getByRole("button", { name: "Send to connected trackers" }),
    ).toHaveCount(0);
    expect(await linear.issues()).toHaveLength(1);
    expect(await github.issues()).toHaveLength(1);
  });
});

test("a paused webhook holds reports and sends them when it is resumed @local", async ({
  owner,
  hook,
}) => {
  const { page, org, user } = owner;
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const base = `/orgs/${org.id}/projects/${project.id}/integrations`;
  const { destination } = await call(`${base}/webhook`, {
    token: user.token,
    method: "POST",
    body: { url: hook.url, events: ["session.completed"] },
  });
  await call(`${base}/${destination.id}`, {
    token: user.token,
    method: "PATCH",
    body: { status: "paused" },
  });

  await record(project, { url: `${ORIGIN}/held`, transcript: SAID });
  // The worker picks the delivery up (for a moment it is "Sending"), sees the pause and puts it back for ten
  // minutes without spending a try. Open the page once it has, so the log shows the held state, not the moment.
  await expect
    .poll(async () => {
      const { deliveries } = await call<{
        deliveries: { status: string; nextAttemptAt: string | null }[];
      }>(`${base}/deliveries`, { token: user.token });
      const [d] = deliveries;
      return (
        d?.status === "pending" &&
        !!d.nextAttemptAt &&
        Date.parse(d.nextAttemptAt) > Date.now() + 60_000
      );
    })
    .toBe(true);
  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  await expect(page.getByText("Paused: new reports are held")).toBeVisible();
  await expect(page.getByRole("row", { name: /Pending/ })).toContainText(
    "Held while the destination is paused",
  );
  expect(hook.received).toHaveLength(0);

  await act.click(
    destinationsOf(page).getByRole("button", { name: "Resume", exact: true }),
  );
  await expect.poll(() => hook.received.length).toBe(1);
  expect(hook.received[0].body.type).toBe("session.completed");

  // Which events it is sent can be changed afterwards.
  await act.click(page.getByRole("button", { name: "Change events" }));
  const dialog = page.getByRole("dialog", {
    name: "Events this webhook is sent",
  });
  await dialog.getByRole("checkbox", { name: /Ticket created/ }).check();
  await dialog.getByRole("button", { name: "Save events" }).click();
  await expect(dialog).toBeHidden();
  await expect(destinationsOf(page)).toContainText(
    "Events: session.completed, ticket.created",
  );
});

test("a provider that sends the browser back with an error is reported on the Integrations page @local", async ({
  owner,
}) => {
  const { page } = owner;
  // The callback knows no organisation on a failure: /dashboard carries the notice to the org's Integrations page.
  await page.goto("/integrations/callback/linear?error=access_denied");
  await expect(page).toHaveURL(
    /\/dashboard\/[^/]+\/settings\/integrations\?notice=provider_refused/,
  );
  await expect(
    page.getByRole("status").filter({
      hasText: "The provider refused the connection.",
    }),
  ).toBeVisible();
});
