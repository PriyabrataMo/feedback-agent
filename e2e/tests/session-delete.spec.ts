import fs from "node:fs";
import path from "node:path";
import {
  addMember,
  ApiError,
  call,
  createProject,
  record,
  SAID,
} from "../support/api";
import { act } from "../support/act";
import { API, CLIP, DATA_DIR, OWN_STACK } from "../support/env";
import { expect, test } from "../support/fixtures";

const ORIGIN = "https://shop.test";

/** The status a dashboard API call answers with (the call helper throws on anything but 2xx). */
const statusOf = async (path: string, token: string, method = "GET") =>
  (
    await fetch(`${API}${path}`, {
      method,
      headers: { authorization: `Bearer ${token}` },
    })
  ).status;

test.describe("deleting a session", () => {
  test("an admin deletes a session from its page: recording, replay, delivery log and all, and nothing else @local", async ({
    owner,
    hook,
  }) => {
    const { page, org, user } = owner;
    const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
    const base = `/orgs/${org.id}/projects/${project.id}/integrations`;
    await call(`${base}/webhook`, {
      token: user.token,
      method: "POST",
      body: { url: hook.url, events: ["session.completed"] },
    });
    const doomed = await record(project, {
      url: `${ORIGIN}/doomed`,
      userId: "dana",
      media: fs.readFileSync(CLIP),
      events: [{ type: 4, data: { href: `${ORIGIN}/doomed` }, timestamp: 1 }],
      transcript: [{ role: "user", text: "Delete this report", at: 500 }],
    });
    // The neighbour says something too: a session that reports nothing makes no delivery to keep.
    const kept = await record(project, {
      url: `${ORIGIN}/kept`,
      userId: "eli",
      transcript: SAID,
    });
    const deliveries = () =>
      call<{ deliveries: { sessionId: string; test: boolean }[] }>(
        `${base}/deliveries`,
        { token: user.token },
      ).then((answer) => answer.deliveries.filter((d) => !d.test));
    await expect
      .poll(async () => (await deliveries()).map((d) => d.sessionId).sort())
      .toEqual([doomed, kept].sort());
    const stored = path.join(DATA_DIR, "api", "objects", org.id);
    // The suite's own stack keeps recordings on disk, so the files of one session can be looked for there
    // (the emptied folders stay, so only files count).
    const onDisk = (id: string) =>
      fs.existsSync(stored) &&
      fs
        .readdirSync(stored, { recursive: true, withFileTypes: true })
        .some(
          (entry) =>
            entry.isFile() &&
            path.join(entry.parentPath, entry.name).includes(id),
        );
    if (OWN_STACK) expect(onDisk(doomed)).toBe(true);
    expect(
      await statusOf(`/orgs/${org.id}/sessions/${doomed}/media`, user.token),
    ).toBe(200);

    await page.goto(`${owner.dash}/sessions/${doomed}`);
    await expect(page.locator("h1 + p")).toHaveText(`${ORIGIN}/doomed`);

    await test.step("cancelling the confirmation deletes nothing", async () => {
      await act.click(page.getByRole("button", { name: "Delete session" }));
      const dialog = page.getByRole("dialog", { name: "Delete this session?" });
      await expect(dialog).toContainText("deleted for good");
      await dialog.getByRole("button", { name: "Cancel" }).click();
      await expect(dialog).toBeHidden();
      expect(
        await statusOf(`/orgs/${org.id}/sessions/${doomed}`, user.token),
      ).toBe(200);
    });

    await test.step("confirming deletes it and returns to the list", async () => {
      await act.click(page.getByRole("button", { name: "Delete session" }));
      const dialog = page.getByRole("dialog", { name: "Delete this session?" });
      await dialog.getByRole("button", { name: "Delete session" }).click();
      await expect(page).toHaveURL(new RegExp(`${owner.dash}/sessions$`));
      await expect(
        page
          .locator("[data-sonner-toast]")
          .filter({ hasText: "Session deleted" }),
      ).toBeVisible();
      await expect(page.getByRole("row", { name: /eli/ })).toBeVisible(); // the other one is still listed
      await expect(page.getByRole("row", { name: /dana/ })).toHaveCount(0);
    });

    await test.step("every trace of it is gone, the neighbour is untouched", async () => {
      for (const part of ["", "/media", "/events"]) {
        expect(
          await statusOf(
            `/orgs/${org.id}/sessions/${doomed}${part}`,
            user.token,
          ),
        ).toBe(404);
      }
      expect(
        await statusOf(`/orgs/${org.id}/sessions/${kept}`, user.token),
      ).toBe(200);
      const left = await deliveries();
      expect(left.map((d) => d.sessionId)).toEqual([kept]); // its delivery log went with it, the neighbour's did not
      if (OWN_STACK) expect(onDisk(doomed)).toBe(false); // the stored media and replay are removed too

      await page.goto(`${owner.dash}/sessions/${doomed}`);
      await expect(
        page.getByRole("heading", { name: "Not found" }),
      ).toBeVisible();
    });

    await test.step("the audit log records who deleted which session", async () => {
      await page.goto(`${owner.dash}/settings`);
      const log = page.locator("section").filter({
        has: page.getByRole("heading", { name: "Audit log", exact: true }),
      });
      await expect(
        log.getByRole("row", { name: /session\.deleted/ }),
      ).toContainText("QA owner");
    });
  });

  test("a member cannot delete a session: no button on the page, and the API refuses @local", async ({
    owner,
    as,
  }) => {
    const { org, user } = owner;
    const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
    const id = await record(project, { url: `${ORIGIN}/mine`, userId: "dana" });
    const member = await addMember(user, org.id, "member");
    const theirs = await as(member);

    await theirs.goto(`${owner.dash}/sessions/${id}`);
    await expect(theirs.locator("h1 + p")).toHaveText(`${ORIGIN}/mine`);
    await expect(
      theirs.getByRole("button", { name: "Delete session" }),
    ).toHaveCount(0);

    await expect(
      call(`/orgs/${org.id}/sessions/${id}`, {
        token: member.token,
        method: "DELETE",
      }),
    ).rejects.toMatchObject({ status: 403 } satisfies Partial<ApiError>);
    expect(await statusOf(`/orgs/${org.id}/sessions/${id}`, user.token)).toBe(
      200,
    );
  });
});
