import { rand } from "../support/api";
import { act } from "../support/act";
import { hasDb } from "../support/db";
import { expect, test } from "../support/fixtures";

// These post to the real API's waitlist route (5 a minute per visitor), so each run makes just two.
//
// Skipped until `feat/waitlist-api` (branch 6) is merged: until then the landing form posts to the web app's own
// route, not to the API, so there is no row in the API's waitlist database to find. That branch turns them back on.

test.skip("the landing page's waitlist form signs someone up", async ({
  page,
  db,
}) => {
  const email = `qa-e2e-${rand()}@example.test`;
  await page.goto("/");
  const form = page.locator("#waitlist");
  await act.fill(form.getByLabel("Email address"), email);
  await form.getByRole("button", { name: "Join the waitlist" }).click();

  await expect(form.getByRole("status")).toContainText("You’re on the list.");
  await expect(form.getByLabel("Email address")).toBeHidden(); // the form is replaced by the answer
  if (hasDb) await expect.poll(() => db.waitlist(email)).toBe(1);
});

test.skip("a visitor can add pilot details, and a bad address is refused before it is sent", async ({
  page,
  db,
}) => {
  const email = `qa-e2e-pilot-${rand()}@example.test`;
  await page.goto("/");
  const form = page.locator("#waitlist");
  const address = form.getByLabel("Email address");

  await act.fill(address, "not-an-address");
  await form.getByRole("button", { name: "Join the waitlist" }).click();
  await expect(address).toHaveJSProperty("validity.typeMismatch", true);
  await expect(form.getByRole("status")).toHaveCount(0);

  await address.fill(email);
  await form
    .getByRole("button", { name: /Interested in a design-partner pilot/ })
    .click();
  await form.getByLabel(/^Company/).fill("QA Co");
  await form.getByLabel(/^Your role/).selectOption("engineering");
  await form
    .getByLabel(/^How do bug reports reach engineering/)
    .fill("Support pastes them into Linear.");
  await form.getByRole("button", { name: "Join the waitlist" }).click();

  await expect(form.getByRole("status")).toContainText("Request received.");
  if (hasDb) await expect.poll(() => db.waitlist(email)).toBe(1);
});
