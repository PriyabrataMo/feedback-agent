import type { Locator, Page } from "@playwright/test";
import { call, createProject } from "../support/api";
import { expectAccessible } from "../support/axe";
import { expect, test } from "../support/fixtures";
import { CARD } from "../support/site";

// The widget on a customer's page, end to end: the page, the SDK served by the web app, the API's data plane,
// and the dashboard. What a headless browser lacks (a tab to share, a microphone, a voice model) is stood in
// for (support/media.ts); everything after that is the real code.

test("a report made from a customer's page shows up in the dashboard @local", async ({
  owner,
  reporter,
  site,
}) => {
  const { page, org, user } = owner;
  const project = await createProject(user.token, org.id, "Acme", [
    site.origin,
  ]);
  site.key = project.publicKey;

  await test.step("open the widget and record a report", async () => {
    await reporter.goto(site.origin);
    await reporter.getByRole("button", { name: "Report a problem" }).click();
    await expect(
      reporter.getByRole("dialog", { name: "Report a problem" }),
    ).toContainText("Show us what went wrong");
    // The recorder hands over its first chunk after a few seconds. Done before that can leave nothing to upload
    // on a busy machine (the encoder has not produced a frame yet), so the report waits for that chunk.
    const firstChunk = reporter.waitForRequest(
      (req) => req.url().includes("/upload-url"),
      { timeout: 30_000 },
    );
    await reporter.getByRole("button", { name: "Start recording" }).click();

    await expect(
      reporter.getByText("Recording. Describe the problem."),
    ).toBeVisible();
    await expect(
      reporter.getByText("Hello! What problem are you running into?"),
    ).toBeVisible(); // the mock agent

    await reporter.getByRole("button", { name: "Pay now" }).click(); // a console error and a failing request
    await firstChunk;
    await reporter.getByRole("button", { name: "Done" }).click();
    await expect(
      reporter
        .getByRole("status")
        .filter({ hasText: "Thanks, your report was sent" }),
    ).toBeVisible();
  });

  await test.step("the session is in the list", async () => {
    await page.goto(`${owner.dash}/sessions`);
    const row = page.getByRole("row", {
      name: new RegExp(site.origin.replace("http://", "")),
    });
    await expect(row).toContainText("Ended");
    await expect(row).toContainText("Acme");
    await expect(row).toContainText("Anonymous");
    await row.getByRole("link").first().click();
    await expect(page).toHaveURL(/\/sessions\/ses_/);
  });

  await test.step("it carries the recording, the replay, the transcript and the diagnostics", async () => {
    await expect(page.getByRole("list", { name: "Transcript" })).toContainText(
      "Hello! What problem are you running into?",
    );

    // The replay shows the customer's page, and the card number is not in it.
    const replay = page.frameLocator(
      'iframe[title="Replay of the user\'s page"]',
    );
    await expect(
      replay.getByRole("heading", { name: "Acme checkout" }),
    ).toBeVisible();
    const card = replay.locator("input[name=cardnumber]");
    await expect(card).toBeVisible();
    await expect(card).not.toHaveValue(new RegExp(CARD.split(" ")[0]));
    await expect(page.getByText(CARD)).toHaveCount(0);

    // The recording is the other half of the one player: the Video switch.
    await page.getByRole("button", { name: "Video", exact: true }).click();
    const video = page.locator("video");
    await expect(video).toBeVisible();
    await expect
      .poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState))
      .toBeGreaterThanOrEqual(1);
    await expect(
      page.getByText("The recording could not be loaded."),
    ).toHaveCount(0);

    // The page's own diagnostics: the console error, and the failed request with its status.
    await page.getByRole("tab", { name: /^Console/ }).click();
    await expect(
      page.getByRole("list", { name: "Console" }).getByRole("button", {
        name: /TypeError: total is undefined/,
      }),
    ).toBeVisible();
    await page.getByRole("tab", { name: /^Network/ }).click();
    await expect(
      page.getByRole("list", { name: "Network" }).getByRole("button", {
        name: new RegExp(`POST ${site.origin}/api/pay 500`),
      }),
    ).toBeVisible();
  });
});

test("the widget opens and cancels without recording anything @local", async ({
  owner,
  reporter,
  site,
}) => {
  const project = await createProject(owner.user.token, owner.org.id, "Acme", [
    site.origin,
  ]);
  site.key = project.publicKey;

  await reporter.goto(site.origin);
  const launcher = reporter.getByRole("button", { name: "Report a problem" });
  await launcher.click();
  await expect(launcher).toBeHidden();
  await reporter.getByRole("button", { name: "Not now" }).click(); // the widget is not a React app: nothing to hydrate
  await expect(launcher).toBeVisible();

  const { sessions } = await call(`/orgs/${owner.org.id}/sessions`, {
    token: owner.user.token,
  });
  expect(sessions).toEqual([]);
});

const dialog = (page: Page) =>
  page.getByRole("dialog", { name: "Report a problem" });

async function tryToStart(page: Page, origin: string) {
  await page.goto(origin);
  await page.getByRole("button", { name: "Report a problem" }).click();
  await page.getByRole("button", { name: "Start recording" }).click();
}

test("a page no project allows cannot report, and is told it could not be reached @local", async ({
  owner,
  reporter,
  site,
}) => {
  // The browser stops the request before the API can say why (no project lists this page, so the preflight is
  // refused): the widget sees no answer, and says what that can mean.
  const project = await createProject(owner.user.token, owner.org.id, "Acme", [
    "https://somewhere-else.test",
  ]);
  site.key = project.publicKey;

  await tryToStart(reporter, site.origin);
  await expect(dialog(reporter).getByRole("alert")).toContainText(
    "We couldn't reach Showbug from this page",
  );
  await expect(dialog(reporter).getByRole("alert")).toContainText(
    "make sure it is allowed in Showbug",
  );

  const { sessions } = await call(`/orgs/${owner.org.id}/sessions`, {
    token: owner.user.token,
  });
  expect(sessions).toEqual([]);
});

test("a page that used the wrong key is told its site is not allowed, and who can fix it @local", async ({
  owner,
  reporter,
  site,
}) => {
  // This page is allowed by one project, and the snippet carries the key of another that does not list it. The
  // preflight passes (some project allows the page), so the API's 403 can be read and the widget can word it.
  await createProject(owner.user.token, owner.org.id, "Shop", [site.origin]);
  const other = await createProject(owner.user.token, owner.org.id, "Other", [
    "https://somewhere-else.test",
  ]);
  site.key = other.publicKey;

  await tryToStart(reporter, site.origin);
  await expect(dialog(reporter).getByRole("alert")).toHaveText(
    "This site isn't allowed to send reports. The site owner can add it in Showbug.",
  );

  const { sessions } = await call(`/orgs/${owner.org.id}/sessions`, {
    token: owner.user.token,
  });
  expect(sessions).toEqual([]);
});

test("a key that does not exist turns the widget off with a reason @local", async ({
  owner,
  reporter,
  site,
}) => {
  await createProject(owner.user.token, owner.org.id, "Acme", [site.origin]);
  site.key = "pk_not_a_key_of_anyone";

  await reporter.goto(site.origin);
  await reporter.getByRole("button", { name: "Report a problem" }).click();
  await reporter.getByRole("button", { name: "Start" }).click();
  await expect(
    reporter.getByText("Reporting is turned off on this site right now."),
  ).toBeVisible();
});

test.describe("the widget by keyboard", () => {
  /** Opens the widget on the customer's page, by keyboard, and returns its parts. */
  async function open(
    owner: { user: { token: string }; org: { id: string } },
    page: Page,
    site: { origin: string; key: string },
  ) {
    const project = await createProject(
      owner.user.token,
      owner.org.id,
      "Acme",
      [site.origin],
    );
    site.key = project.publicKey;
    await page.goto(site.origin);
    const launcher = page.getByRole("button", { name: "Report a problem" });
    await launcher.focus();
    await page.keyboard.press("Enter");
    const panel = dialog(page);
    await expect(panel).toBeVisible();
    return { launcher, panel };
  }
  /** Whether the focus is inside the widget (its host holds it; the launcher is hidden while it is open). */
  const inWidget = (page: Page) =>
    page.evaluate(
      () =>
        document.activeElement?.classList.contains("showbug-widget") ?? false,
    );

  test("Start takes the keyboard to Done, Done to Close, and Close back to the button @local", async ({
    owner,
    reporter,
    site,
  }) => {
    const { launcher, panel } = await open(owner, reporter, site);
    await expect(
      panel.getByRole("button", { name: "Start recording" }),
    ).toBeFocused();
    await reporter.keyboard.press("Enter");
    const done = panel.getByRole("button", { name: "Done" });
    await expect(
      reporter.getByText("Recording. Describe the problem."),
    ).toBeVisible();
    await expect(done).toBeFocused();

    await reporter.keyboard.press("Enter");
    const close = panel.getByRole("button", { name: "Close" });
    await expect(close).toBeFocused();
    await reporter.keyboard.press("Enter");
    await expect(launcher).toBeFocused();
  });

  test("the sent screen closes by itself and gives the keyboard back to the button @local", async ({
    owner,
    reporter,
    site,
  }) => {
    const { launcher, panel } = await open(owner, reporter, site);
    await reporter.keyboard.press("Enter");
    const done = panel.getByRole("button", { name: "Done" });
    await expect(done).toBeEnabled();
    await done.press("Enter");
    await expect(
      panel
        .getByRole("status")
        .filter({ hasText: "Thanks, your report was sent" }),
    ).toBeVisible();
    await expect(launcher).toBeFocused({ timeout: 10_000 });
  });

  test("the open widget is modal: Tab stays in it, and Escape closes it from anywhere @local", async ({
    owner,
    reporter,
    site,
  }) => {
    const { launcher, panel } = await open(owner, reporter, site);
    await expect(panel).toHaveAttribute("aria-modal", "true");
    for (const key of ["Tab", "Shift+Tab"]) {
      for (let i = 0; i < 6; i++) {
        await reporter.keyboard.press(key);
        expect(await inWidget(reporter), `${key} #${i + 1}`).toBe(true);
      }
    }

    // A click on the page takes the focus out of it; Escape still closes it.
    await reporter.getByRole("heading", { name: "Acme checkout" }).click();
    expect(await inWidget(reporter)).toBe(false);
    await reporter.keyboard.press("Escape");
    await expect(panel).toBeHidden();
    await expect(launcher).toBeFocused();
  });

  test("while recording the page stays usable, and Escape brings the keyboard back to Done @local", async ({
    owner,
    reporter,
    site,
  }) => {
    const { panel } = await open(owner, reporter, site);
    await reporter.keyboard.press("Enter");
    const done = panel.getByRole("button", { name: "Done" });
    await expect(done).toBeFocused();
    // The visitor shows the problem on the page itself, so the panel lets the keyboard out while it records.
    await expect(panel).toHaveAttribute("aria-modal", "false");
    const pay = reporter.getByRole("button", { name: "Pay now" });
    await tabUntil(reporter, pay);
    await reporter.keyboard.press("Escape");
    await expect(done).toBeFocused();
    await expect(panel).toBeVisible(); // still recording: Escape does not throw the report away
  });

  test("at 320 px the open widget fits on the screen @local", async ({
    owner,
    reporter,
    site,
  }) => {
    await reporter.setViewportSize({ width: 320, height: 640 });
    const { panel } = await open(owner, reporter, site);
    const box = (await panel.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(320);
  });

  test("axe finds nothing serious in the open widget @local", async ({
    owner,
    reporter,
    site,
  }) => {
    const { panel } = await open(owner, reporter, site);
    await panel.getByText("What is recorded?").click();
    await expectAccessible(reporter, "the open widget");
  });
});

async function tabUntil(page: Page, target: Locator, max = 20) {
  for (let i = 0; i < max; i++) {
    await page.keyboard.press("Tab");
    if (await target.evaluate((el) => el === document.activeElement)) return;
  }
  throw new Error("Tab never reached the target");
}
