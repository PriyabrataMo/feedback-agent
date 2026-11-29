import { createHash } from "node:crypto";
import type { Page } from "@playwright/test";
import { call, createProject, record, SAID } from "../support/api";
import { act } from "../support/act";
import { BASE_URL, LINEAR_CLIENT_ID, SESSION_COOKIE } from "../support/env";
import { expect, test } from "../support/fixtures";
import { provider } from "../support/providers";

const ORIGIN = "https://shop.test";

const connectionsOf = (page: Page) =>
  page.locator("section").filter({
    has: page.getByRole("heading", { name: "Connections", exact: true }),
  });

/**
 * The browser's trip to Linear, played by the test: Linear's sign-in page is never loaded (it cannot be, without a
 * Linear account); the request to its authorize URL is answered with what Linear sends when the person says yes, a
 * redirect back to the dashboard with a code and the state it was given. Everything after that is real: the dashboard's
 * callback route, the API's code exchange with the fake token endpoint, the sealed tokens, the refresh.
 */
async function linearSaysYes(
  page: Page,
  code: string,
  session: string,
): Promise<{ authorize: () => URL }> {
  // The callback route answers with a redirect built from the address Next believes it is served on, and the
  // suite's production build (`next start -H 127.0.0.1`, a standalone output) believes `localhost`. Behind the real
  // proxy that is the public host. Here the signed-in cookie is also given to that name, so the redirect lands signed in.
  await page.context().addCookies([
    {
      name: SESSION_COOKIE,
      value: session,
      url: BASE_URL.replace("127.0.0.1", "localhost"),
    },
  ]);
  let seen: URL | undefined;
  await page.route("https://linear.app/oauth/authorize**", async (route) => {
    seen = new URL(route.request().url());
    const back = new URL(seen.searchParams.get("redirect_uri")!);
    back.searchParams.set("code", code);
    back.searchParams.set("state", seen.searchParams.get("state")!);
    await route.fulfill({ status: 302, headers: { location: back.href } });
  });
  return {
    authorize: () => {
      if (!seen) throw new Error("the browser never went to Linear");
      return seen;
    },
  };
}

/** The dashboard's answer to the provider's redirect back (a redirect itself, to where the person is sent next). */
const calledBack = (page: Page) =>
  page.waitForResponse(
    (res) => new URL(res.url()).pathname === "/integrations/callback/linear",
  );

test("connect Linear with OAuth: the grant is exchanged, an expired token is refreshed, reports are delivered and a disconnect revokes @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const linear = provider("linear");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const connections = connectionsOf(page);
  const trip = await linearSaysYes(page, linear.code, user.token);

  await test.step("Connect Linear sends the person to Linear, and the redirect back makes the connection", async () => {
    await page.goto(`${owner.dash}/settings/integrations`);
    await act.click(page.getByRole("button", { name: "Connect Linear" }));
    await expect(page).toHaveURL(/\/settings\/integrations\?notice=connected/);
    await expect(
      page.getByText("Connected. Choose where reports should go."),
    ).toBeVisible();
    await expect(connections).toContainText(`Connected as ${linear.name}`);
    await expect(connections).toContainText("OAuth");
    await expect(connections).toContainText("Connected"); // not "Needs reconnecting"

    // What Linear was asked: this app, a code flow, PKCE, the dashboard's own callback.
    const asked = trip.authorize().searchParams;
    expect(asked.get("client_id")).toBe(LINEAR_CLIENT_ID);
    expect(asked.get("response_type")).toBe("code");
    expect(asked.get("redirect_uri")).toBe(
      `${BASE_URL}/integrations/callback/linear`,
    );
    expect(asked.get("scope")).toContain("issues:create");
    expect(asked.get("code_challenge_method")).toBe("S256");
    expect(asked.get("state")).toBeTruthy();

    // What Linear's token endpoint then received: the verifier that goes with that challenge, never the challenge.
    const { exchanges } = await linear.oauth();
    expect(exchanges).toHaveLength(1);
    expect(exchanges[0]!.clientId).toBe(LINEAR_CLIENT_ID);
    expect(exchanges[0]!.redirectUri).toBe(asked.get("redirect_uri"));
    expect(
      createHash("sha256").update(exchanges[0]!.verifier).digest("base64url"),
    ).toBe(asked.get("code_challenge"));
  });

  await test.step("the same redirect cannot be replayed", async () => {
    const callback = new URL(
      trip.authorize().searchParams.get("redirect_uri")!,
    );
    callback.searchParams.set("code", linear.code);
    callback.searchParams.set(
      "state",
      trip.authorize().searchParams.get("state")!,
    );
    const answer = calledBack(page);
    await page.goto(callback.href);
    expect(await (await answer).headerValue("location")).toContain(
      "notice=invalid_state",
    );
    // The refusal sends the browser on to the organisation's dashboard: let that finish before the next page is opened.
    await expect(page).toHaveURL(new RegExp(`/dashboard/${org.id}$`));
    expect((await linear.oauth()).exchanges).toHaveLength(1); // no second exchange
    const { connections: all } = await call<{ connections: unknown[] }>(
      `/orgs/${org.id}/connections`,
      { token: user.token },
    );
    expect(all).toHaveLength(1);
  });

  await test.step("a project sends through it, and a report becomes an issue with the OAuth token", async () => {
    await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
    await act.click(
      page.getByRole("button", { name: "Add Linear destination" }),
    );
    const add = page.getByRole("dialog", { name: "Send reports to Linear" });
    await expect(add.getByLabel("Connection")).toContainText(
      `${linear.name} · OAuth`,
    );
    await act.select(add.getByLabel("Team"), { label: "Engineering" });
    await add.getByRole("button", { name: "Add destination" }).click();
    await expect(add).toBeHidden();

    await record(project, {
      url: `${ORIGIN}/pay`,
      userId: "dana",
      transcript: SAID,
    });
    await expect.poll(async () => (await linear.issues()).length).toBe(1);
    expect((await linear.issues())[0]!.target).toBe("team-eng");
    expect((await linear.oauth()).refreshes).toBe(0); // the first token was still good
  });

  await test.step("a test with an expired access token refreshes it and passes, and the connection stays usable", async () => {
    await linear.expire();
    await page.goto(`${owner.dash}/settings/integrations`);
    await act.click(
      connections.getByRole("button", { name: "Test connection" }),
    );
    await expect(connections.getByRole("status")).toContainText(
      "Last test passed",
    );
    await expect(connections).toContainText("Connected");
    await expect(connections).not.toContainText("Needs reconnecting");
    await expect(connections).not.toContainText("refused its credentials");
    expect((await linear.oauth()).refreshes).toBe(1);

    await page.reload(); // kept, not just shown
    await expect(connections.getByRole("status")).toContainText(
      "Last test passed",
    );
  });

  await test.step("the pickers work with an expired token too", async () => {
    await linear.expire();
    await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
    await act.click(
      page.getByRole("button", { name: "Add Linear destination" }),
    );
    const add = page.getByRole("dialog", { name: "Send reports to Linear" });
    await expect(add.getByLabel("Team")).toContainText("Operations"); // listed by Linear, after a refresh
    await add.getByRole("button", { name: "Cancel" }).click();
    expect((await linear.oauth()).refreshes).toBe(2);
  });

  await test.step("a report sent after the token ran out is still delivered", async () => {
    await linear.expire();
    await record(project, {
      url: `${ORIGIN}/refund`,
      userId: "eli",
      transcript: SAID,
    });
    await expect.poll(async () => (await linear.issues()).length).toBe(2);
    expect((await linear.oauth()).refreshes).toBe(3);
  });

  await test.step("disconnecting tells Linear to revoke the grant", async () => {
    const { access } = await linear.oauth();
    await page.goto(`${owner.dash}/settings/integrations`);
    await act.click(connections.getByRole("button", { name: "Disconnect" }));
    const confirm = page.getByRole("dialog", {
      name: `Disconnect Linear (${linear.name})?`,
    });
    await expect(confirm).toContainText("asks Linear to revoke its access");
    await confirm.getByRole("button", { name: "Disconnect" }).click();
    await expect(page.getByText("Nothing connected yet.")).toBeVisible();
    await expect
      .poll(async () => (await linear.oauth()).revoked)
      .toEqual([access]);
  });
});

test("a Linear that refuses the code makes no connection @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const linear = provider("linear");
  const trip = await linearSaysYes(page, `${linear.code}-revoked`, user.token);

  await page.goto(`${owner.dash}/settings/integrations`);
  const answer = calledBack(page);
  await act.click(page.getByRole("button", { name: "Connect Linear" }));
  expect(await (await answer).headerValue("location")).toContain(
    "notice=provider_refused",
  );
  expect(trip.authorize().searchParams.get("state")).toBeTruthy();
  const { connections } = await call<{ connections: unknown[] }>(
    `/orgs/${org.id}/connections`,
    { token: user.token },
  );
  expect(connections).toHaveLength(0);
});

// A failed callback (a replayed link, a refusal, an outage) lands on the Integrations page with the reason.
test("a failed connection says why on the page the person lands on @local", async ({
  owner,
}) => {
  const { page, user } = owner;
  const linear = provider("linear");
  await linearSaysYes(page, `${linear.code}-revoked`, user.token);
  await page.goto(`${owner.dash}/settings/integrations`);
  await act.click(page.getByRole("button", { name: "Connect Linear" }));
  await expect(
    page.getByText("The provider refused the connection."),
  ).toBeVisible({ timeout: 5_000 });
});
