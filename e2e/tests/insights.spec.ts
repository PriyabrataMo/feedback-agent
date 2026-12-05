import { addMember, call, createProject, rand, record } from "../support/api";
import { act } from "../support/act";
import { expectAccessible } from "../support/axe";
import { consoleErrors } from "../support/console";
import { LINEAR_PORT } from "../support/env";
import { expect, test } from "../support/fixtures";
import { expectRows } from "../support/sessions";

const ORIGIN = "https://shop.test";
/** Something the reporter said: a session that reported nothing is not sent to any integration. */
const SAID = [
  { role: "user" as const, text: "The pay button does nothing", at: 1 },
];

test("Insights shows the reports by severity, and a breakdown opens its sessions @local", async ({
  owner,
  db,
}) => {
  const { page, org, user } = owner;
  const errors = consoleErrors(page);
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const drafted = (id: string) =>
    expect
      .poll(() =>
        call<{ summaryStatus: string }>(`/orgs/${org.id}/sessions/${id}`, {
          token: user.token,
        }).then((s) => s.summaryStatus),
      )
      .toBe("ready");
  const make = async (
    userId: string,
    browser: string,
    severity: "high" | "low" | "critical",
  ) => {
    const id = await record(project, { url: `${ORIGIN}/cart`, userId });
    await drafted(id); // the severity goes on the summary's draft, so it has to be written first
    await db.adjust(id, {
      env: { browser, os: "macOS", page: "/cart", release: "1.4.0" },
      severity,
    });
    return id;
  };
  await make("ann", "Chrome", "high");
  await make("bob", "Chrome", "low");
  await make("cy", "Firefox", "critical");

  await page.goto(`${owner.dash}/insights`);
  await expect(page.getByRole("heading", { name: "Insights" })).toBeVisible();

  await test.step("the totals and the chart", async () => {
    const tile = (name: string) =>
      page.locator(".rounded-card").filter({ hasText: name }).first();
    await expect(tile("Reports")).toContainText("3");
    await expect(tile("High or critical")).toContainText("2");
    await expect(tile("People reporting")).toContainText("3");
    // Every series is named beside its colour, and the figures are there as a table.
    for (const name of ["Low", "Medium", "High", "Critical", "Not rated"])
      await expect(
        page.getByRole("listitem").filter({ hasText: new RegExp(`^${name}$`) }),
      ).toBeVisible();
    // Each name has its swatch, painted: the legend sits outside the chart, where the chart's colour variables are not
    // set, and its swatches drew nothing.
    const swatches = await page
      .getByRole("listitem")
      .filter({ hasText: /^(Low|Medium|High|Critical|Not rated)$/ })
      .locator("span[aria-hidden]")
      .evaluateAll((spans) =>
        spans.map((span) => getComputedStyle(span).backgroundColor),
      );
    expect(swatches).toHaveLength(5);
    for (const colour of swatches)
      expect(colour).not.toMatch(/^(rgba\(0, 0, 0, 0\)|transparent)$/);
    expect(new Set(swatches).size).toBeGreaterThan(1);
    await page.getByText("Show as a table").click();
    const today = page.getByRole("table").getByRole("row").nth(1);
    await expect(today).toContainText("3"); // the total of today's row
    await expect(page.getByRole("list", { name: "Top pages" })).toContainText(
      "/cart",
    );
  });

  await expectAccessible(page, "insights");

  await test.step("a breakdown value lists its sessions, and the chip clears it", async () => {
    await act.click(
      page
        .getByRole("list", { name: "Browser" })
        .getByRole("link", { name: "Chrome" }),
    );
    await expect(page).toHaveURL(/\/sessions\?browser=Chrome$/);
    await expectRows(page, ["ann", "bob"]);
    const chip = page.getByRole("button", { name: /Browser: Chrome/ });
    await act.click(chip);
    await expectRows(page, ["ann", "bob", "cy"]);
  });

  await test.step("the range is in the address", async () => {
    await page.goto(`${owner.dash}/insights?days=7`);
    await expect(page.getByLabel("Range")).toHaveValue("7");
    await expect(
      page.locator(".rounded-card").filter({ hasText: "Reports" }).first(),
    ).toContainText("3");
  });

  expect(errors).toEqual([]);
});

test("comment on a moment, mention a teammate, edit and delete it @local", async ({
  owner,
  db,
}) => {
  const { page, org, user } = owner;
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const teammate = await addMember(user, org.id, "member");
  const { members } = await call<{
    members: { userId: string; name: string | null; email: string }[];
  }>(`/orgs/${org.id}/members`, { token: user.token });
  const named = members.find((m) => m.userId === teammate.id)!;
  const tag = named.name || named.email;
  const sessionId = await record(project, {
    url: `${ORIGIN}/pay`,
    userId: "dana",
  });
  await db.adjust(sessionId, {
    env: { browser: "Safari", os: "iOS", device: "Mobile", release: "2.0.1" },
  });
  const comments = () =>
    call<{ comments: { body: string; atMs: number | null }[] }>(
      `/orgs/${org.id}/sessions/${sessionId}/comments`,
      { token: user.token },
    ).then((answer) => answer.comments);

  await page.goto(`${owner.dash}/sessions/${sessionId}`);

  await test.step("the environment it was recorded in", async () => {
    await page.getByRole("tab", { name: "Details" }).click();
    const env = page.locator("section").filter({
      has: page.getByRole("heading", { name: "Environment" }),
    });
    await expect(env).toContainText("Safari");
    await expect(env).toContainText("iOS");
    await expect(env).toContainText("2.0.1");
  });

  await test.step("a comment that names a teammate queues them an email", async () => {
    await act.click(page.getByRole("tab", { name: /^Comments/ }));
    await expect(page.getByText("No comments yet.")).toBeVisible();
    const box = page.getByLabel("Add a comment");
    await act.fill(box, "The pay button does nothing here, ");
    await act.click(page.getByRole("button", { name: "Mention" }));
    await page.getByRole("menuitem", { name: new RegExp(tag) }).click();
    await expect(box).toHaveValue(`The pay button does nothing here, @${tag} `);
    await box.press("End");
    await box.pressSequentially("can you look?");
    await page.getByRole("button", { name: "Comment", exact: true }).click();
    const list = page.getByRole("list", { name: "Comments" });
    await expect(list).toContainText("can you look?");
    await expect(list).toContainText(`Told ${tag}`);
    await expect(page.getByRole("tab", { name: /^Comments/ })).toContainText(
      "1",
    );
    await expect
      .poll(async () => (await db.emails(teammate.email)).map((e) => e.kind))
      .toEqual(["mention"]);
    const [mail] = await db.emails(teammate.email);
    expect(mail!.data.url).toContain(`/sessions/${sessionId}`);
    expect(await db.emails(user.email)).toEqual([]); // never the author
  });

  await expectAccessible(page, "session comments");

  await test.step("edit it, then delete it", async () => {
    await act.click(page.getByRole("button", { name: "Edit comment" }));
    const edit = page.getByLabel("Edit the comment");
    await edit.fill("Fixed in 2.0.2.");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    const list = page.getByRole("list", { name: "Comments" });
    await expect(list).toContainText("Fixed in 2.0.2.");
    await expect(list).toContainText("edited");
    expect((await comments()).map((c) => c.body)).toEqual(["Fixed in 2.0.2."]);

    await list.getByRole("button", { name: "Delete" }).click();
    await page
      .getByRole("dialog", { name: "Delete this comment?" })
      .getByRole("button", { name: "Delete comment" })
      .click();
    await expect(page.getByText("No comments yet.")).toBeVisible();
    expect(await comments()).toEqual([]);
  });

  await test.step("a link to a moment opens on the comments", async () => {
    await call(`/orgs/${org.id}/sessions/${sessionId}/comments`, {
      token: user.token,
      method: "POST",
      body: { body: "Here it freezes", atMs: 4000, mentions: [] },
    });
    await page.goto(`${owner.dash}/sessions/${sessionId}?t=4000`);
    await expect(page.getByRole("tab", { name: /^Comments/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await expect(
      page.getByRole("button", { name: "Play from 0:04" }),
    ).toBeVisible();
  });
});

test("a member chooses their own notification emails @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const prefs = () =>
    call<{ preferences: Record<string, boolean> }>(
      `/orgs/${org.id}/notifications/preferences`,
      { token: user.token },
    ).then((answer) => answer.preferences);

  await page.goto(`${owner.dash}/settings`);
  await act.click(page.getByRole("link", { name: "Choose emails" }));
  await expect(
    page.getByRole("heading", { name: "Notifications" }),
  ).toBeVisible();
  await expect(page.getByText(user.email)).toBeVisible();

  const every = page.getByRole("switch", { name: "Every new report" });
  const high = page.getByRole("switch", { name: "High and critical reports" });
  await expect(every).not.toBeChecked();
  await expect(high).toBeChecked();
  await act.click(every);
  await expect(every).toBeChecked();
  await act.click(high);
  await expect(high).not.toBeChecked();
  await expect.poll(prefs).toMatchObject({
    newReport: true,
    highSeverity: false,
    mentions: true,
  });

  await page.reload();
  await expect(every).toBeChecked();
  await expect(high).not.toBeChecked();
  await expectAccessible(page, "notifications");
});

test("post reports to Slack, test the channel, and hold back the low ones @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const channel = `/services/T0E2E/B0E2E/${rand()}${rand()}`;
  const posts = () =>
    fetch(`http://127.0.0.1:${LINEAR_PORT}/__slack?path=${channel}`).then(
      (res) => res.json() as Promise<{ attachments?: unknown[] }[]>,
    );
  const destinations = page.locator("section").filter({
    has: page.getByRole("heading", { name: "Destinations", exact: true }),
  });

  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);

  await test.step("a URL that is not Slack's is refused", async () => {
    await act.click(page.getByRole("button", { name: "Add Slack" }));
    const dialog = page.getByRole("dialog", { name: "Post reports to Slack" });
    await dialog.getByLabel("Webhook URL").fill("https://example.com/hook");
    await dialog.getByRole("button", { name: "Add Slack" }).click();
    await expect(dialog.getByRole("alert")).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
  });

  await test.step("add the channel, send a test message", async () => {
    await act.click(page.getByRole("button", { name: "Add Slack" }));
    const dialog = page.getByRole("dialog", { name: "Post reports to Slack" });
    await dialog
      .getByLabel("Webhook URL")
      .fill(`https://hooks.slack.com${channel}`);
    await dialog.getByRole("button", { name: "Add Slack" }).click();
    await expect(dialog).toBeHidden();
    await expect(destinations).toContainText("Slack");
    await expect(destinations).toContainText("Incoming webhook");
    // The URL is a credential: it is not on the page.
    await expect(page.locator("body")).not.toContainText(channel);

    await page.getByRole("button", { name: "Send test message" }).click();
    await expect(page.getByText(/^Test passed/)).toBeVisible();
    await expect.poll(async () => (await posts()).length).toBe(1);
  });

  await test.step("a finished report is posted to the channel", async () => {
    await record(project, {
      url: `${ORIGIN}/pay`,
      userId: "dana",
      transcript: SAID,
    });
    await expect.poll(async () => (await posts()).length).toBe(2);
    const [, report] = await posts();
    expect(JSON.stringify(report)).toContain("/dashboard/");
  });

  await test.step("only high and critical reports, when it is set so", async () => {
    await act.select(destinations.getByLabel("Post"), "high");
    await expect(page.getByText("Saved")).toBeVisible();
    await record(project, {
      url: `${ORIGIN}/cart`,
      userId: "eve",
      transcript: SAID,
    });
    // The fallback summary of the e2e stack rates nothing high: the report is skipped, not posted.
    await expect
      .poll(() =>
        call<{ deliveries: { status: string }[] }>(
          `/orgs/${org.id}/projects/${project.id}/integrations/deliveries`,
          { token: user.token },
        ).then((a) => a.deliveries.map((d) => d.status)),
      )
      .toContain("cancelled");
    expect(await posts()).toHaveLength(2);
  });

  await expectAccessible(page, "slack destination");
});
