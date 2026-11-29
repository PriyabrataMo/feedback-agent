import { ApiError, addMember, call, rand, signIn } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";

test("invite someone, see the invite's status, change their role and remove them @local", async ({
  owner,
  as,
}) => {
  const { page, org } = owner;
  const invitee = await signIn("invitee"); // someone with an account who has not joined yet
  const invites = page.getByRole("table").filter({ hasText: "Expires" });
  const people = page.getByRole("table").filter({ hasText: "Joined" });

  await page.goto(`${owner.dash}/members`);
  await expect(page.getByRole("heading", { name: "People (1)" })).toBeVisible();
  await expect(people.getByRole("row", { name: /\(you\)/ })).toContainText(
    "Owner",
  );

  await test.step("send the invite", async () => {
    await act.fill(page.getByLabel("Email"), invitee.email);
    await expect(
      page.getByRole("combobox", { name: "Role", exact: true }),
    ).toHaveValue("member");
    await page.getByRole("button", { name: "Send invite" }).click();

    // Queued, not "sent": the email goes out a moment later, and may yet fail.
    const link = page
      .getByRole("status")
      .filter({ hasText: "Invitation queued for" });
    await expect(link).toContainText(invitee.email);
    await expect(link).toContainText(`/invite/`);
    await expect(
      page.getByRole("heading", { name: "Invites (1)" }),
    ).toBeVisible();
    // The message goes out through the queue: "Sending…" turns into "Sent" without a reload.
    await expect(
      invites.getByRole("row", { name: new RegExp(invitee.email) }),
    ).toContainText("Sent");
    await expect(
      invites.getByRole("row", { name: new RegExp(invitee.email) }),
    ).toContainText("Member");

    await page.getByRole("button", { name: "Copy link", exact: true }).click();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toMatch(
      /\/invite\/\S+$/,
    );
  });

  await test.step("the invitee accepts from the link", async () => {
    const url = await page.evaluate(() => navigator.clipboard.readText());
    const theirs = await as(invitee);
    await theirs.goto(url);
    await expect(
      theirs.getByRole("heading", { name: `Join ${org.name}` }),
    ).toBeVisible();
    await act.click(theirs.getByRole("button", { name: "Accept invite" }));
    await expect(theirs).toHaveURL(new RegExp(`/dashboard/${org.id}$`));
    await expect(
      theirs.getByRole("heading", { level: 1, name: "Projects" }),
    ).toBeVisible();
  });

  const row = people.getByRole("row", { name: /QA invitee/ });
  await test.step("the invite reads as accepted and the invitee is a member", async () => {
    await page.reload();
    await expect(
      page.getByRole("heading", { name: "People (2)" }),
    ).toBeVisible();
    await expect(
      invites.getByRole("row", { name: new RegExp(invitee.email) }),
    ).toContainText("Accepted");
    await expect(
      row.getByRole("combobox", { name: "Role of QA invitee" }),
    ).toHaveValue("member");
  });

  await test.step("change the role", async () => {
    await act.select(
      row.getByRole("combobox", { name: "Role of QA invitee" }),
      "admin",
    );
    await expect(page.getByText("Role updated")).toBeVisible();
    await page.reload();
    await expect(
      row.getByRole("combobox", { name: "Role of QA invitee" }),
    ).toHaveValue("admin");
  });

  await test.step("remove the member", async () => {
    await act.click(row.getByRole("button", { name: "Remove" }));
    const dialog = page.getByRole("dialog", { name: "Remove QA invitee?" });
    await dialog.getByRole("button", { name: "Remove member" }).click();
    await expect(page.getByText("Member removed")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "People (1)" }),
    ).toBeVisible();
    await expect(row).toHaveCount(0);
  });
});

test("an invite can be sent again and revoked @local", async ({ owner }) => {
  const { page } = owner;
  const email = `qa-invited-${rand()}@example.test`;
  const row = page.getByRole("row", { name: new RegExp(email) });

  await page.goto(`${owner.dash}/members`);
  await act.fill(page.getByLabel("Email"), email);
  await page
    .getByRole("combobox", { name: "Role", exact: true })
    .selectOption("viewer");
  await page.getByRole("button", { name: "Send invite" }).click();
  await expect(row).toContainText("Viewer");
  await expect(row).toContainText("Sent");

  // One email to an address a minute: sent again at once, it is refused, and the message says how long to wait.
  await row
    .getByRole("button", { name: `Resend the invite to ${email}` })
    .click();
  await expect(
    page.getByText(
      /^Too many requests\. Try again in (\d+ seconds|1 minute)\.$/,
    ),
  ).toBeVisible();

  await row.getByRole("button", { name: "Revoke" }).click();
  const dialog = page.getByRole("dialog", { name: "Revoke this invite?" });
  await expect(dialog).toContainText(email);
  await dialog.getByRole("button", { name: "Revoke invite" }).click();
  await expect(page.getByText("Invite revoked")).toBeVisible();
  await expect(row.getByRole("button", { name: "Revoke" })).toBeHidden();
});

/** The invite token at the end of an invite link. */
const tokenOf = (url: string) => url.split("/invite/")[1]!;
const previewStatus = (url: string) =>
  call(`/invites/${tokenOf(url)}`).then(
    () => 200,
    (error: ApiError) => error.status,
  );

test("a pending invite's link can be copied again later, which replaces it, and a toast never covers the row @local", async ({
  owner,
}) => {
  const { page } = owner;
  await page.setViewportSize({ width: 1440, height: 900 });
  const email = `qa-invited-${rand()}@example.test`;
  const row = page.getByRole("row", { name: new RegExp(email) });

  await page.goto(`${owner.dash}/members`);
  await act.fill(page.getByLabel("Email"), email);
  await page.getByRole("button", { name: "Send invite" }).click();
  const first = await page
    .getByRole("status")
    .filter({ hasText: "Invitation queued for" })
    .locator("code")
    .innerText();
  await expect(row).toContainText("Sent");
  await page.reload(); // the link shown at sending is gone now
  await expect(page.getByRole("status").locator("code")).toHaveCount(0);

  await test.step("a toast leaves the row's actions free", async () => {
    // The row at the bottom of the window, where a toast in the bottom right corner used to sit on its buttons.
    const at = (await row.boundingBox())!;
    await page.setViewportSize({
      width: 1440,
      height: Math.round(at.y + at.height + 8),
    });
    await act.click(
      row.getByRole("button", { name: `Resend the invite to ${email}` }),
    );
    const toast = page.locator("[data-sonner-toast]");
    await expect(toast).toContainText("Too many requests");
    const button = row.getByRole("button", { name: `Copy link for ${email}` });
    const [a, b] = [await toast.boundingBox(), await button.boundingBox()];
    const apart =
      a!.x + a!.width <= b!.x ||
      b!.x + b!.width <= a!.x ||
      a!.y + a!.height <= b!.y ||
      b!.y + b!.height <= a!.y;
    expect(apart).toBe(true);
    await button.click({ timeout: 3000 });
    await expect(toast).toBeVisible(); // clicked while the toast was up
  });

  await test.step("a new link replaces the old one", async () => {
    const dialog = page.getByRole("dialog", {
      name: "Make a new link for this invite?",
    });
    await expect(dialog).toContainText("stops working");
    await dialog.getByRole("button", { name: "Make new link" }).click();
    const shown = page
      .getByRole("status")
      .filter({ hasText: `New link for ${email}` });
    await expect(shown).toContainText("no longer work");
    const second = await shown.locator("code").innerText();
    expect(second).not.toEqual(first);
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
      second,
    );
    expect(await previewStatus(first)).toBe(404);
    expect(await previewStatus(second)).toBe(200);
    await expect(row).toContainText("Sent"); // still the same invite
  });

  await test.step("the audit log says who made it", async () => {
    await page.goto(`${owner.dash}/settings`);
    await expect(page.getByText("Invite link renewed")).toBeVisible();
  });
});

test("an invite only works for the address it was sent to @local", async ({
  owner,
  as,
}) => {
  const { page } = owner;
  const stranger = await signIn("stranger");
  const email = `qa-invited-${rand()}@example.test`;

  await page.goto(`${owner.dash}/members`);
  await act.fill(page.getByLabel("Email"), email);
  await page.getByRole("button", { name: "Send invite" }).click();
  await page.getByRole("button", { name: "Copy link", exact: true }).click();
  const url = await page.evaluate(() => navigator.clipboard.readText());

  const theirs = await as(stranger);
  await theirs.goto(url);
  await expect(
    theirs
      .getByRole("alert")
      .filter({ hasText: "This invite can only be accepted by" }),
  ).toContainText(email);
  await expect(
    theirs.getByRole("button", { name: "Accept invite" }),
  ).toBeHidden();
});

test("a member can read the team but not change it @local", async ({
  owner,
  as,
}) => {
  const member = await addMember(owner.user, owner.org.id, "member");
  const theirs = await as(member);

  await theirs.goto(`${owner.dash}/members`);
  await expect(
    theirs.getByRole("heading", { name: "People (2)" }),
  ).toBeVisible();
  await expect(
    theirs.getByRole("heading", { name: "Invite someone" }),
  ).toBeHidden();
  await expect(theirs.getByRole("combobox", { name: /^Role of/ })).toHaveCount(
    0,
  );
  await expect(theirs.getByRole("button", { name: "Remove" })).toHaveCount(0);

  // The sidebar's "New project" is for admins too.
  await theirs.goto(owner.dash);
  await expect(
    theirs.getByRole("heading", { level: 1, name: "Projects" }),
  ).toBeVisible();
  await expect(theirs.getByRole("button", { name: "New project" })).toHaveCount(
    0,
  );
});

test("someone who is removed loses the organisation @local", async ({
  owner,
  as,
}) => {
  const member = await addMember(owner.user, owner.org.id, "viewer");
  const theirs = await as(member);
  await theirs.goto(owner.dash);
  await expect(
    theirs.getByRole("heading", { level: 1, name: "Projects" }),
  ).toBeVisible();

  await owner.page.goto(`${owner.dash}/members`);
  const row = owner.page.getByRole("row", { name: /QA viewer/ });
  await act.click(row.getByRole("button", { name: "Remove" }));
  await owner.page
    .getByRole("dialog", { name: "Remove QA viewer?" })
    .getByRole("button", { name: "Remove member" })
    .click();
  await expect(owner.page.getByText("Member removed")).toBeVisible();

  await theirs.reload();
  await expect(
    theirs.getByRole("heading", { level: 1, name: "Projects" }),
  ).toBeHidden();
  await expect(
    theirs.getByText(/Not found|no longer exists/i).first(),
  ).toBeVisible();
});
