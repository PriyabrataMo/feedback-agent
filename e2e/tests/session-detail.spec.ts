import fs from "node:fs";
import type { Page } from "@playwright/test";
import { call, createOrg, createProject, record, signIn } from "../support/api";
import { act } from "../support/act";
import type { TestDb } from "../support/db";
import { consoleErrors } from "../support/console";
import { CLIP } from "../support/env";
import { expect, test, type Owner } from "../support/fixtures";
import { replay } from "../support/rrweb";

const ORIGIN = "https://shop.test";
const SUMMARY = "Pay button fails with a server error";

/** A session with everything the page shows: replay, video, a three-line transcript and a timeline. */
async function richSession(owner: Owner, db: TestDb) {
  const project = await createProject(owner.user.token, owner.org.id, "Shop", [
    ORIGIN,
  ]);
  const t0 = Date.now();
  const id = await record(project, {
    url: `${ORIGIN}/checkout`,
    userId: "dana",
    events: replay(t0),
    media: fs.readFileSync(CLIP),
    transcript: [
      { role: "agent", text: "What problem are you running into?", at: 300 },
      {
        role: "user",
        text: "The pay button fails with a server error",
        at: 1200,
      },
      { role: "agent", text: "Thanks, I have what I need", at: 2400 },
    ],
    context: {
      consoleLogs: [
        { level: "warn", message: "Deprecated API used", at: t0 + 1800 },
      ],
    },
  });
  await db.adjust(id, { summary: SUMMARY, title: SUMMARY });
  return id;
}

/** A card of the page, found by its heading (a section has no landmark name of its own). */
const section = (page: Page, title: string) =>
  page
    .locator("section")
    .filter({ has: page.getByRole("heading", { name: title, exact: true }) });

const player = (page: Page) => ({
  position: page.getByRole("slider", { name: "Replay position" }),
  video: page.locator("video"),
  frame: page.frameLocator('iframe[title="Replay of the user\'s page"]'),
});

test.describe("session detail", () => {
  test("shows who reported what, and the ticket's state @local", async ({
    owner,
    db,
  }) => {
    const id = await richSession(owner, db);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions/${id}`);

    await expect(
      page.getByRole("heading", { level: 1, name: SUMMARY }),
    ).toBeVisible();
    await expect(page.locator("h1 + p")).toHaveText(`${ORIGIN}/checkout`); // the page it was recorded on
    await expect(
      page.getByText("Ended", { exact: true }).first(),
    ).toBeVisible();

    await page.getByRole("tab", { name: "Details" }).click();
    const details = section(page, "Details");
    await expect(details).toContainText("dana");
    await expect(details.locator("code")).toHaveText(id);

    // What was stored is in the collapsed block of raw data, for whoever debugs a recording.
    await page.getByText("Raw page context and model usage").click();
    await expect(
      page.getByText("Stored: 1 video chunks, 1 replay segments"),
    ).toBeVisible();

    // No tracker is connected, and the panel points the way to connect one.
    const ticket = section(page, "Ticket");
    await expect(ticket).toContainText("No tracker");
    await expect(ticket).toContainText(
      "No issue tracker is connected to this project.",
    );
    const { projectId } = await call(`/orgs/${owner.org.id}/sessions/${id}`, {
      token: owner.user.token,
    });
    const connect = ticket.getByRole("link", { name: "Connect a tracker" });
    await expect(connect).toHaveAttribute(
      "href",
      `${owner.dash}/projects/${projectId}/integrations`,
    );
    await connect.click();
    await expect(page).toHaveURL(
      `${owner.dash}/projects/${projectId}/integrations`,
    );
    await expect(
      page.getByRole("heading", { level: 1, name: "Integrations" }),
    ).toBeVisible();
  });

  test("a ticket that failed shows why, and can be queued again @local", async ({
    owner,
    db,
  }) => {
    const id = await richSession(owner, db);
    await db.adjust(id, { ticketFailed: "Linear answered 401: bad API key" });
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions/${id}`);

    // A banner under the title says it, wherever the reader is on the page.
    await expect(
      page.getByRole("alert").filter({ hasText: "Linear answered 401" }),
    ).toContainText("Linear answered 401: bad API key");
    await page.getByRole("tab", { name: "Details" }).click();
    const ticket = section(page, "Ticket");
    await expect(ticket).toContainText("Failed");
    await expect(ticket).toContainText("Linear answered 401: bad API key");
    await expect(
      ticket.getByRole("link", { name: "Connect a tracker" }),
    ).toHaveCount(0);
    await act.click(ticket.getByRole("button", { name: "Retry ticket" }));
    // The failure was made up in the database, so there is no delivery to queue and no destination to send to.
    await expect(
      page.getByText(/There is nothing to send it to/),
    ).toBeVisible();
  });

  test("replays the page the reporter saw, and plays it @local", async ({
    owner,
    db,
  }) => {
    const id = await richSession(owner, db);
    const { page } = owner;
    const { position, frame } = player(page);
    await page.goto(`${owner.dash}/sessions/${id}`);

    await expect(
      frame.getByRole("heading", { name: "Checkout" }),
    ).toBeVisible();
    await expect(frame.getByRole("button", { name: "Pay now" })).toBeVisible();
    await expect(position).toHaveAttribute("aria-valuetext", "0:00 of 0:03");

    const controls = page.getByRole("group", { name: "Replay controls" });
    await act.click(controls.getByRole("button", { name: "Play replay" }));
    await expect(
      controls.getByRole("button", { name: "Pause replay" }),
    ).toBeVisible();
    await controls.getByRole("button", { name: "Pause replay" }).click();
    await expect(
      controls.getByRole("button", { name: "Play replay" }),
    ).toBeVisible();

    // The same button plays the recording when the Video tab is on, and is named for it.
    await page.getByRole("button", { name: "Video", exact: true }).click();
    await expect(
      controls.getByRole("button", { name: "Play video" }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Replay", exact: true }).click();

    const speeds = page.getByRole("group", { name: "Playback speed" });
    await speeds.getByRole("button", { name: "2×" }).click();
    await expect(speeds.getByRole("button", { name: "2×" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(speeds.getByRole("button", { name: "1×" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    await position.fill("2000");
    await expect(position).toHaveAttribute("aria-valuetext", "0:02 of 0:03");
  });

  test("a transcript line jumps the replay and the recording to that moment @local", async ({
    owner,
    db,
  }) => {
    const id = await richSession(owner, db);
    const { page } = owner;
    const { position, video } = player(page);
    await page.goto(`${owner.dash}/sessions/${id}`);

    const transcript = page.getByRole("list", { name: "Transcript" });
    await expect(transcript.getByRole("listitem")).toHaveCount(3);
    await expect(position).toHaveValue("0");
    await expect
      .poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState))
      .toBeGreaterThanOrEqual(1);

    await act.click(
      transcript.getByRole("button", {
        name: /^0:02 Agent Thanks, I have what I need/,
      }),
    );
    // The replay plays on from there, so the position only ever moves forward from the line's time.
    await expect
      .poll(async () => Number(await position.inputValue()))
      .toBeGreaterThanOrEqual(2400);
    await expect
      .poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime))
      .toBeGreaterThanOrEqual(2.3);
  });

  test("the console and the network list what the page did, and an entry jumps to it @local", async ({
    owner,
    db,
  }) => {
    const id = await richSession(owner, db);
    const { page } = owner;
    const { position, video } = player(page);
    await page.goto(`${owner.dash}/sessions/${id}`);

    // Console: page loads and console output, with the errors among them.
    await page.getByRole("tab", { name: /^Console/ }).click();
    const consoleList = page.getByRole("list", { name: "Console" });
    await expect(consoleList.getByRole("listitem")).toHaveCount(3);
    await expect(
      consoleList.getByRole("button", {
        name: /^0:01 https:\/\/shop\.test\/checkout/,
      }),
    ).toBeVisible();
    await expect(
      consoleList.getByRole("button", {
        name: /^0:01 Deprecated API used/,
      }),
    ).toBeVisible();

    const error = consoleList.getByRole("button", {
      name: /^0:02 TypeError: total is undefined/,
    });
    await act.click(error);
    await expect(position).toHaveAttribute("aria-valuetext", "0:02 of 0:03"); // jumps without playing
    await expect(error).toHaveAttribute("aria-current", "true");
    await expect
      .poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime))
      .toBeCloseTo(2, 0);

    // "Errors only" leaves the warning and the error, and the page load goes.
    await page.getByRole("switch", { name: "Errors only" }).check();
    await expect(consoleList.getByRole("listitem")).toHaveCount(2);

    // Network: the status has a column of its own.
    await page.getByRole("tab", { name: /^Network/ }).click();
    const request = page
      .getByRole("list", { name: "Network" })
      .getByRole("button", {
        name: /^0:02 POST https:\/\/shop\.test\/api\/pay 500/,
      });
    await expect(request).toBeVisible();
    await expect(request).toHaveAccessibleDescription(
      "Failed request. Jump to this moment.",
    );
    await expect(request.getByText("500", { exact: true })).toBeVisible();
  });

  test("a session without a replay, a recording or a transcript says so @local", async ({
    owner,
  }) => {
    const project = await createProject(
      owner.user.token,
      owner.org.id,
      "Bare",
      [ORIGIN],
    );
    const id = await record(project);
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions/${id}`);

    // It is named like any other (every ended session is summarised), whatever it holds.
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(
      page.getByText(/No replay was recorded for this session/),
    ).toBeVisible();
    await expect(
      page.getByText("No screen recording was uploaded for this session."),
    ).toBeVisible();
    await page.getByRole("tab", { name: /^Transcript/ }).click();
    await expect(page.getByText("No transcript captured.")).toBeVisible();
    await page.getByRole("tab", { name: /^Console/ }).click();
    await expect(
      page.getByText("This page logged nothing during the report."),
    ).toBeVisible();
    await page.getByRole("tab", { name: /^Network/ }).click();
    await expect(
      page.getByText("No requests during the report."),
    ).toBeVisible();
    await expect(page.locator("video")).toHaveCount(0);
    // Nothing was said and the page showed nothing, so no ticket was made, and the Ticket section says why.
    await page.getByRole("tab", { name: /^Details/ }).click();
    await expect(page.getByText(/Nothing was reported/)).toBeVisible();
  });

  test("a session still recording says so @local", async ({ owner }) => {
    const project = await createProject(
      owner.user.token,
      owner.org.id,
      "Live",
      [ORIGIN],
    );
    const id = await record(project, { open: true });
    const { page } = owner;
    await page.goto(`${owner.dash}/sessions/${id}`);

    await expect(
      page.getByText("Recording", { exact: true }).first(),
    ).toBeVisible();
    // The Summary tab, open first, says why it is empty instead of showing an empty box.
    await expect(
      page
        .getByRole("tabpanel")
        .getByText(
          "Still recording. The summary is written when the report ends.",
        ),
    ).toBeVisible();
    await page.getByRole("tab", { name: "Details" }).click();
    await expect(page.getByText("Still recording")).toBeVisible();
    await expect(
      page.getByText("A ticket is drafted when the recording ends."),
    ).toBeVisible();
  });

  test("every tab of the report panel is in view, at 1024, 1280 and 1440 px @local", async ({
    owner,
    db,
  }) => {
    const id = await richSession(owner, db);
    const { page } = owner;
    for (const width of [1024, 1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`${owner.dash}/sessions/${id}`);
      const list = page.getByRole("tablist", { name: "Report" });
      const tabs = list.getByRole("tab");
      // Summary, Transcript, Console, Network, Comments, Details.
      await expect(tabs).toHaveCount(6);
      const box = (await list.boundingBox())!;
      // Nothing hidden behind a sideways scroll: a scrolled row hid Comments and Details with no sign of them.
      expect(
        await list.evaluate((el) => el.scrollWidth - el.clientWidth),
        `${width} px`,
      ).toBeLessThanOrEqual(0);
      for (const tab of await tabs.all()) {
        const t = (await tab.boundingBox())!;
        expect(
          t.x,
          `${await tab.textContent()} at ${width} px`,
        ).toBeGreaterThanOrEqual(box.x);
        expect(
          t.x + t.width,
          `${await tab.textContent()} at ${width} px`,
        ).toBeLessThanOrEqual(box.x + box.width + 0.5);
      }
      // The last one opens with a click, where it is.
      await tabs.last().click();
      await expect(tabs.last()).toHaveAttribute("aria-selected", "true");
    }
  });

  test("a session that does not exist is not found, and nothing fails in the console", async ({
    owner,
  }) => {
    const { page } = owner;
    const errors = consoleErrors(page);
    await page.goto(`${owner.dash}/sessions/ses_0000000000000000`);
    await expect(
      page.getByRole("heading", { name: "Not found" }),
    ).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(errors).toEqual([]);
  });

  test("another organisation's session is not found @local", async ({
    owner,
    db,
    as,
  }) => {
    const id = await richSession(owner, db);
    const outsider = await signIn("outsider");
    const theirs = await createOrg(outsider.token, "outsider-org");
    const page = await as(outsider);

    await page.goto(`/dashboard/${theirs.id}/sessions/${id}`); // their own org, someone else's session
    await expect(
      page.getByText(/Not found|no longer exists/i).first(),
    ).toBeVisible();
    await expect(page.getByText(SUMMARY)).toBeHidden();
  });
});
