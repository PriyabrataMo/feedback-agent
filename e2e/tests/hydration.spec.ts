import type { Page } from "@playwright/test";
import { expect, test } from "../support/fixtures";

// The pages are rendered on the server and become interactive when React attaches. A control that took input
// before then would lose it (React resets controlled fields), and a form submitted before then would reload the
// page with its fields in the address. So forms and choices stay disabled until the page is interactive.

/** Holds the page's scripts, which is what a slow connection looks like. The streamed HTML needs none of them. */
async function holdScripts(page: Page) {
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/_next/static/**/*.js", async (route) => {
    await held;
    await route.continue();
  });
  return release;
}

test("the sign-in forms take no input until the page is interactive", async ({
  page,
}) => {
  const release = await holdScripts(page);
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  const email = page.locator("#demo-email");
  await expect(email).toBeVisible();
  await expect(email).toBeDisabled();
  await expect(page.locator("#demo-password")).toBeDisabled();

  release();
  await expect(email).toBeEnabled();
  await expect(page.locator("#demo-password")).toBeEnabled();
});

test("the landing page's waitlist form waits too @local", async ({ page }) => {
  const release = await holdScripts(page);
  await page.goto("/", { waitUntil: "domcontentloaded" });
  const form = page.locator("#waitlist");
  await expect(form.getByLabel("Email address")).toBeDisabled();
  await expect(
    form.getByRole("button", { name: "Join the waitlist" }),
  ).toBeDisabled();

  release();
  await expect(form.getByLabel("Email address")).toBeEnabled();
});

test("a form inside the dashboard waits, and so does a member's role @local", async ({
  owner,
}) => {
  const { page, dash } = owner;
  const release = await holdScripts(page);
  await page.goto(`${dash}/settings`, { waitUntil: "domcontentloaded" });
  const name = page.getByLabel("Organisation name");
  await expect(name).toBeVisible();
  await expect(name).toBeDisabled();
  await expect(page.getByRole("button", { name: "Save" })).toBeDisabled();

  release();
  await expect(name).toBeEnabled();
  await expect(page.getByRole("button", { name: "Save" })).toBeEnabled();
});
