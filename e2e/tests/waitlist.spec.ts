import { rand } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";

// These post to the landing page's own waitlist route (5 a minute per visitor), which stores the sign-up in the
// stack's waitlist database, so each run makes just two and reads them back from that database. They need it: @local.
//
// When the waitlist moves to the API (`feat/waitlist-api`) the form will post there instead; both write to
// `<db>_waitlist`, so the assertions below keep holding.

test("the landing page's waitlist form signs someone up @local", async ({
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
  await expect.poll(() => db.waitlist(email)).toBe(1);
  const stored = await db.waitlistEntry(email);
  expect(stored).toMatchObject({
    email,
    emailDomain: "example.test",
    source: "landing-waitlist",
    submitCount: 1,
  });
  expect(stored?.company ?? null).toBeNull();
});

test("a visitor can add pilot details, and a bad address is refused before it is sent @local", async ({
  page,
  db,
}) => {
  const email = `qa-e2e-pilot-${rand()}@example.test`;
  await page.goto("/");
  const form = page.locator("#waitlist");
  const address = form.getByLabel("Email address");
  const posted: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/api/waitlist")) posted.push(request.url());
  });

  await act.fill(address, "not-an-address");
  await form.getByRole("button", { name: "Join the waitlist" }).click();
  await expect(address).toHaveJSProperty("validity.typeMismatch", true);
  await expect(form.getByRole("status")).toHaveCount(0);
  expect(posted).toHaveLength(0); // refused in the browser: nothing was sent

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
  await expect.poll(() => db.waitlist(email)).toBe(1);
  expect(await db.waitlistEntry(email)).toMatchObject({
    email,
    company: "QA Co",
    role: "engineering",
    workflow: "Support pastes them into Linear.",
    source: "landing-pilot",
  });
  expect(posted).toHaveLength(1);
});
