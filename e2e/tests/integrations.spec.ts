import { call, createProject, record } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";
import { signatureValid } from "../support/webhook";

const ORIGIN = "https://shop.test";

test("add a webhook, test it, see deliveries in the log, retry a failed one @local", async ({
  owner,
  hook,
}) => {
  const { page, org, user } = owner;
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const deliveries = () =>
    call<{ deliveries: { status: string; event: string }[] }>(
      `/orgs/${org.id}/projects/${project.id}/integrations/deliveries`,
      { token: user.token },
    ).then((answer) => answer.deliveries);
  let secret = "";
  const destinations = page.locator("section").filter({
    has: page.getByRole("heading", { name: "Destinations", exact: true }),
  });

  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  await expect(page.getByText("Nothing connected yet.")).toBeVisible();
  await expect(page.getByText("No deliveries yet")).toBeVisible();

  await test.step("add the webhook; its signing secret is shown once", async () => {
    await act.click(page.getByRole("button", { name: "Add webhook" }));
    const dialog = page.getByRole("dialog", { name: "Add a webhook" });
    await dialog.getByLabel("Endpoint URL").fill(hook.url);
    await dialog.getByRole("checkbox", { name: /Ticket created/ }).uncheck(); // sessions only
    await dialog.getByRole("button", { name: "Add webhook" }).click();

    await expect(
      dialog.getByText(
        "Copy the signing secret now. It will not be shown again.",
      ),
    ).toBeVisible();
    secret = (await dialog.locator("code").first().textContent())!;
    expect(secret).toMatch(/^whsec_/);
    await dialog.getByRole("button", { name: "Done" }).click();

    await expect(destinations).toContainText("Active");
    await expect(destinations.getByLabel("Endpoint URL")).toHaveValue(hook.url);
    await expect(destinations).toContainText("Events: session.completed");
  });

  await test.step("send a test event: it arrives, signed", async () => {
    await page.getByRole("button", { name: "Send test event" }).click();
    await expect(page.getByText(/^Test passed \(HTTP 200\)/)).toBeVisible();
    await expect.poll(() => hook.received.length).toBe(1);
    const [ping] = hook.received;
    expect(ping.body.type).toBe("ping");
    expect(
      signatureValid(
        ping.headers["showbug-signature"] as string,
        secret,
        ping.raw,
      ),
    ).toBe(true);
  });

  await test.step("a finished report is delivered and logged", async () => {
    const sessionId = await record(project, {
      url: `${ORIGIN}/pay`,
      userId: "dana",
    });
    await expect
      .poll(
        () =>
          hook.received.filter((d) => d.body.type === "session.completed")
            .length,
      )
      .toBe(1);
    const sent = hook.received.find(
      (d) => d.body.type === "session.completed",
    )!;
    expect(sent.body.data).toMatchObject({
      session_id: sessionId,
      project_id: project.id,
      org_id: org.id,
      session: { url: `${ORIGIN}/pay` },
    });
    expect(
      signatureValid(
        sent.headers["showbug-signature"] as string,
        secret,
        sent.raw,
      ),
    ).toBe(true);

    await expect
      .poll(async () => (await deliveries()).map((d) => d.status))
      .toEqual(["succeeded"]);
    await page.reload();
    const row = page.getByRole("row", { name: /session\.completed/ });
    await expect(row).toContainText("Webhook");
    await expect(row).toContainText("Delivered");
    await expect(row).toContainText("1/12");
    await expect(row).toContainText("HTTP 200");
    await expect(
      row.getByRole("link", { name: "session.completed" }),
    ).toHaveAttribute("href", new RegExp(`/sessions/${sessionId}$`));
  });

  await test.step("a delivery that keeps failing ends as Failed, and Retry sends it again", async () => {
    hook.answer(400);
    await record(project, { url: `${ORIGIN}/refund`, userId: "eve" });
    await expect
      .poll(
        async () =>
          (await deliveries()).filter((d) => d.status === "dead").length,
      )
      .toBe(1);

    await page.reload();
    const failed = page.getByRole("row", { name: /Failed/ });
    await expect(failed).toContainText("webhook returned HTTP 400");
    await expect(failed).toContainText("3/12");

    hook.answer(200); // the receiver is fixed; now retry
    await act.click(failed.getByRole("button", { name: "Retry" }));
    await expect(page.getByText("Queued again")).toBeVisible();
    await expect
      .poll(
        async () =>
          (await deliveries()).filter((d) => d.status === "succeeded").length,
      )
      .toBe(2);
    await page.reload();
    await expect(page.getByRole("row", { name: /Delivered/ })).toHaveCount(2);
    await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
  });

  await test.step("pause, resume and remove it", async () => {
    await destinations
      .getByRole("button", { name: "Pause", exact: true })
      .click();
    await expect(
      destinations.getByText("Paused", { exact: true }),
    ).toBeVisible();
    await destinations
      .getByRole("button", { name: "Resume", exact: true })
      .click();
    await expect(
      destinations.getByText("Active", { exact: true }),
    ).toBeVisible();

    await destinations.getByRole("button", { name: "Remove" }).click();
    const dialog = page.getByRole("dialog", {
      name: "Remove this Webhook integration?",
    });
    await dialog.getByRole("button", { name: "Remove", exact: true }).click();
    await expect(page.getByText("Nothing connected yet.")).toBeVisible();
  });
});

test("a webhook URL the server refuses is reported @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);

  await act.click(page.getByRole("button", { name: "Add webhook" }));
  const dialog = page.getByRole("dialog", { name: "Add a webhook" });
  await dialog.getByLabel("Endpoint URL").fill("ftp://example.test/hook"); // not http(s)
  await dialog.getByRole("button", { name: "Add webhook" }).click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await expect(dialog.getByText("Copy the signing secret now")).toBeHidden();
});
