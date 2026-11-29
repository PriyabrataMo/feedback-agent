import { ApiError, addMember, call } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";

type SignIn = {
  deviceCode: string;
  userCode: string;
  verificationUriComplete: string;
};

/** What a terminal does first. It has no credential: holding the device code is the proof. */
const startSignIn = (body: object = {}) =>
  call<SignIn>("/device/code", { method: "POST", body });

const collect = (deviceCode: string) =>
  call<{ token: string; orgId: string; name: string }>("/device/token", {
    method: "POST",
    body: { deviceCode },
  });

/** The code of the error a request was answered with. */
async function refusedWith(request: Promise<unknown>) {
  const error = await request.then(
    () => null,
    (e: unknown) => e,
  );
  expect(error).toBeInstanceOf(ApiError);
  return (error as ApiError).body.error.code as string;
}

test.describe("the CLI's browser sign-in", () => {
  test("approve a terminal's sign-in; it collects a working token, once", async ({
    owner,
  }) => {
    const { page, org, user } = owner;
    const request = await startSignIn({
      clientName: "e2e CLI",
      scopes: ["projects:read", "sessions:read"],
    });
    expect(await refusedWith(collect(request.deviceCode))).toBe(
      "authorization_pending",
    );

    await page.goto(request.verificationUriComplete); // the link the terminal prints
    await expect(
      page.getByRole("heading", { level: 1, name: "Approve sign-in?" }),
    ).toBeVisible();
    await expect(
      page.getByText(request.userCode, { exact: true }),
    ).toBeVisible();
    await expect(page.getByText("e2e CLI", { exact: true })).toBeVisible();
    await expect(page.getByText(user.email, { exact: true })).toBeVisible();
    await expect(page.getByText(org.name)).toBeVisible();
    await expect(
      page.getByText("Read-only: it cannot change anything."),
    ).toBeVisible();

    await act.click(page.getByRole("button", { name: "Approve", exact: true }));
    await expect(
      page.getByRole("heading", { level: 1, name: "Approved" }),
    ).toBeVisible();
    await expect(page.getByText("Return to your terminal")).toBeVisible();

    // The terminal's next poll collects the token, and nobody can collect it again.
    const got = await collect(request.deviceCode);
    expect(got.token).toMatch(/^sbp_/);
    expect(got.orgId).toBe(org.id);
    expect(await refusedWith(collect(request.deviceCode))).toBe(
      "invalid_device_code",
    );
    const me = await call("/me", { token: got.token });
    expect(me.token.name).toBe("e2e CLI (browser login)");
    expect(me.token.scopes).toEqual(
      expect.arrayContaining(["projects:read", "sessions:read"]),
    );
    expect(me.token.scopes).not.toContain("projects:write");
    expect(me.orgs.map((o: { id: string }) => o.id)).toEqual([org.id]);

    // Reloading the page afterwards says the same, and the token is listed with the others.
    await page.reload();
    await expect(
      page.getByRole("heading", { level: 1, name: "Approved" }),
    ).toBeVisible();
    await page.goto(`${owner.dash}/settings/tokens`);
    await expect(page.getByText("asks you to approve at")).toBeVisible();
    const row = page.getByRole("row", { name: /e2e CLI \(browser login\)/ });
    await expect(row).toContainText("Active");
    await act.click(row.getByRole("button", { name: "Revoke" }));
    const dialog = page.getByRole("dialog", {
      name: "Revoke “e2e CLI (browser login)”?",
    });
    await dialog.getByRole("button", { name: "Revoke token" }).click();
    await expect(page.getByText("Token revoked")).toBeVisible();
    await expect(call("/me", { token: got.token })).rejects.toMatchObject({
      status: 401,
    });
  });

  test("the code can be typed in, the page says what a write scope allows, and Deny ends the request", async ({
    owner,
  }) => {
    const { page } = owner;
    const request = await startSignIn({
      clientName: "e2e typed",
      scopes: ["projects:write", "sessions:read"],
      expiresInDays: 7,
    });

    await page.goto("/device");
    await expect(
      page.getByRole("heading", {
        level: 1,
        name: "Sign in from your terminal",
      }),
    ).toBeVisible();
    // However it is typed: lower case here, the page shows it as the terminal does.
    await act.fill(page.getByLabel("Code"), request.userCode.toLowerCase());
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(
      page.getByRole("heading", { level: 1, name: "Approve sign-in?" }),
    ).toBeVisible();
    await expect(
      page.getByText(request.userCode, { exact: true }),
    ).toBeVisible();

    // What it would be allowed to do, in words, with the changes called out and the life it would have.
    await expect(
      page.getByText("Change things in this organisation"),
    ).toBeVisible();
    await expect(
      page.getByText(
        "Create projects; change names, limits, status and allowed origins.",
      ),
    ).toBeVisible();
    await expect(
      page.getByText(
        "View recorded sessions, replays, tickets, their facets and the trends.",
      ),
    ).toBeVisible();
    await expect(page.getByText("expires after 7 days")).toBeVisible();

    await act.click(page.getByRole("button", { name: "Deny", exact: true }));
    await expect(
      page.getByRole("heading", { level: 1, name: "Request denied" }),
    ).toBeVisible();
    expect(await refusedWith(collect(request.deviceCode))).toBe(
      "access_denied",
    );
    await page.reload(); // what the page says comes from the server, not from the click
    await expect(
      page.getByRole("heading", { level: 1, name: "Request denied" }),
    ).toBeVisible();
  });

  test("someone who is not an owner or admin cannot approve", async ({
    owner,
    as,
  }) => {
    const viewer = await addMember(owner.user, owner.org.id, "viewer");
    const request = await startSignIn();
    const theirs = await as(viewer);
    await theirs.goto(request.verificationUriComplete);
    await expect(
      theirs.getByRole("heading", {
        level: 1,
        name: "You cannot approve this here",
      }),
    ).toBeVisible();
    await expect(
      theirs.getByRole("button", { name: "Approve", exact: true }),
    ).toHaveCount(0);
    expect(await refusedWith(collect(request.deviceCode))).toBe(
      "authorization_pending",
    );
  });

  test("signed out, the page asks for a sign-in first and remembers the code", async ({
    page,
  }) => {
    await page.goto("/device?code=BCDF-GHJK");
    await expect(page).toHaveURL(/\/login\?next=%2Fdevice%3Fcode%3DBCDF-GHJK$/);
  });

  test("a code nobody knows says so", async ({ owner }) => {
    await owner.page.goto("/device?code=BCDF-GHJK");
    await expect(
      owner.page.getByRole("heading", {
        level: 1,
        name: "We do not recognise that code",
      }),
    ).toBeVisible();
    // The box is offered again.
    await expect(owner.page.getByLabel("Code")).toBeVisible();
  });

  test("a code whose ten minutes are over says so @local", async ({
    owner,
    db,
  }) => {
    const request = await startSignIn();
    await db.expireDeviceCode(request.deviceCode);
    await owner.page.goto(request.verificationUriComplete);
    await expect(
      owner.page.getByRole("heading", {
        level: 1,
        name: "This code has expired",
      }),
    ).toBeVisible();
    expect(await refusedWith(collect(request.deviceCode))).toBe(
      "expired_token",
    );
  });
});
