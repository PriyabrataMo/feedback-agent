import { call } from "../support/api";
import { PUBLIC_DEMO } from "../support/env";
import { expect, test } from "../support/fixtures";
import { provider } from "../support/providers";

// The public demo (docs/public-demo.md) as a visitor meets it: the sample app, the consent gate, a report made
// with the stand-in tab and microphone, and the payoff page with the public GitHub issue. The demo's org and
// project were made by scripts/api.sh with app.cli demo-setup; this test points the project at a fake GitHub repo.

/** The demo project, sending to a GitHub repo only this test uses. */
async function connectGitHub() {
  const github = provider("github", "demo");
  const { token } = await call<{ token: string }>("/auth/dev", {
    method: "POST",
    body: { email: PUBLIC_DEMO.owner, name: "Demo owner" },
  });
  const me = await call<{ orgs: { id: string; name: string }[] }>("/me", {
    token,
  });
  const org = me.orgs.find((o) => o.name === "Showbug demo")!;
  const { projects } = await call<{ projects: { id: string; name: string }[] }>(
    `/orgs/${org.id}/projects`,
    { token },
  );
  const project = projects.find((p) => p.name === "Northwind Billing")!;
  const base = `/orgs/${org.id}/projects/${project.id}/integrations`;
  // A retry finds the last attempt's repo: one destination at a time.
  const { destinations } = await call<{ destinations: { id: string }[] }>(
    base,
    { token },
  );
  for (const d of destinations)
    await call(`${base}/${d.id}`, { token, method: "DELETE" });
  const gh = await call<{ id: string }>(
    `/orgs/${org.id}/connections/github/pat`,
    { token, method: "POST", body: { token: github.credential } },
  );
  await call(base, {
    token,
    method: "POST",
    body: { kind: "github", connectionId: gh.id, repo: `${github.name}/demo` },
  });
  return github;
}

test("a visitor reports a bug in the demo and reads the public issue it became @local", async ({
  reporter,
}) => {
  const github = await connectGitHub();
  const page = reporter;

  await test.step("the widget waits for the visitor's consent", async () => {
    await page.goto("/demo");
    await expect(
      page.getByRole("heading", { name: "A sample app with a few bugs in it" }),
    ).toBeVisible();
    await expect(page.getByText("becomes a public GitHub issue")).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Report a problem" }),
    ).toHaveCount(0);
    await page.getByRole("checkbox", { name: /I understand/ }).check();
    await expect(
      page.getByRole("button", { name: "Report a problem" }),
    ).toBeVisible();
  });

  await test.step("the visitor hits the planted bug and reports it", async () => {
    await page.getByRole("button", { name: "Report a problem" }).click();
    const firstChunk = page.waitForRequest(
      (req) => req.url().includes("/upload-url"),
      { timeout: 30_000 },
    );
    await page.getByRole("button", { name: "Start recording" }).click();
    await expect(
      page.getByText("Recording. Describe the problem."),
    ).toBeVisible();
    await page.getByRole("button", { name: "Pay invoice" }).click(); // a 500 and a console error
    await expect(
      page.getByRole("alert").filter({ hasText: "Something went wrong" }),
    ).toBeVisible();
    await firstChunk;
    await page.getByRole("button", { name: "Done" }).click();
  });

  await test.step("the payoff page shows the report and links the issue", async () => {
    await expect(
      page.getByRole("heading", { name: "Your report" }),
    ).toBeVisible({ timeout: 30_000 });
    const link = page.getByRole("link", { name: "Open the issue on GitHub" });
    await expect(link).toBeVisible({ timeout: 60_000 });
    await expect(link).toHaveAttribute(
      "href",
      new RegExp(`^https://github\\.test/${github.name}/demo/issues/\\d+$`),
    );
    await expect(page.getByText("Summary", { exact: true })).toBeVisible();
    await expect(
      page.getByText(/POST .*\/demo\/api\/pay -> 500/),
    ).toBeVisible();
    await expect(
      page.getByText(/^\[error\] Payment failed for INV-1042/),
    ).toBeVisible();
    await expect(page.getByRole("list", { name: "Transcript" })).toContainText(
      "Hello! What problem are you running into?",
    );
    await expect(page.locator("video")).toHaveCount(0);
  });

  await test.step("the public issue carries no recording and no browser string", async () => {
    const [issue] = await github.issues();
    expect(issue.body).toContain("Filed by the public Showbug demo");
    expect(issue.body).toMatch(/demo\/api\/pay/);
    expect(issue.body).not.toMatch(/Mozilla\/5\.0|\/sessions\/ses_|replay/i);
  });
});
