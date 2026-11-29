import { call, createProject, record, SAID } from "../support/api";
import { act } from "../support/act";
import { expect, test } from "../support/fixtures";
import { provider } from "../support/providers";

const ORIGIN = "https://shop.test";

type Row = {
  status: string;
  kind: string;
  attempts: number;
  lastError: string | null;
  nextAttemptAt: string | null;
};

/** A project sending to GitHub (and, with `linear`, to Linear too) through connections made for this test. */
async function setUp(
  owner: { org: { id: string }; user: { token: string } },
  linear?: ReturnType<typeof provider>,
) {
  const { org, user } = owner;
  const github = provider("github");
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const base = `/orgs/${org.id}/projects/${project.id}/integrations`;
  const gh = await call<{ id: string }>(
    `/orgs/${org.id}/connections/github/pat`,
    { token: user.token, method: "POST", body: { token: github.credential } },
  );
  await call(base, {
    token: user.token,
    method: "POST",
    body: { kind: "github", connectionId: gh.id, repo: `${github.name}/shop` },
  });
  if (linear) {
    const lin = await call<{ id: string }>(
      `/orgs/${org.id}/connections/linear/api-key`,
      {
        token: user.token,
        method: "POST",
        body: { apiKey: linear.credential },
      },
    );
    await call(base, {
      token: user.token,
      method: "POST",
      body: {
        kind: "linear",
        connectionId: lin.id,
        teamId: "team-eng",
        teamName: "Engineering",
      },
    });
  }
  const log = async () =>
    (
      await call<{ deliveries: Row[] }>(`${base}/deliveries`, {
        token: user.token,
      })
    ).deliveries;
  return { github, project, log };
}

/** GitHub's secondary rate limit, saying to come back in an hour. */
const LIMITED = ["3600", "You have exceeded a secondary rate limit"] as const;

test("a delivery waiting an hour for a rate limit can be sent now from the log @local", async ({
  owner,
}) => {
  const { page } = owner;
  const { github, project, log } = await setUp(owner);
  await github.fail(403, 1, ...LIMITED);
  await record(project, { url: `${ORIGIN}/pay`, transcript: SAID });
  await expect
    .poll(async () => {
      const [row] = await log();
      return row?.status === "pending" && row.attempts === 1;
    })
    .toBe(true);

  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  const row = page.getByRole("row").filter({ hasText: "Pending" });
  await expect(row).toContainText("1 of 12 tries");
  await expect(row).toContainText("Next try");
  await act.click(row.getByRole("button", { name: "Retry now" }));
  await expect(page.getByText("Sending now")).toBeVisible();
  await expect.poll(async () => (await github.issues()).length).toBe(1);
  // The log is fetched again: the row says it was delivered, with no button left.
  const done = page.getByRole("row").filter({ hasText: "Delivered" });
  await expect(done).toContainText(`${github.name}/shop#1`, {
    timeout: 15_000,
  });
  await expect(done.getByRole("button", { name: /Retry/ })).toHaveCount(0);
});

test("a token without Issues write fails the delivery at once and says what to fix @local", async ({
  owner,
}) => {
  const { page } = owner;
  const { github, project, log } = await setUp(owner);
  await github.fail(
    403,
    1,
    null,
    "Resource not accessible by personal access token",
  );
  await record(project, { url: `${ORIGIN}/pay`, transcript: SAID });
  await expect.poll(async () => (await log())[0]?.status).toBe("dead");
  const [dead] = await log();
  expect(dead.attempts).toBe(1);

  await page.goto(`${owner.dash}/projects/${project.id}/integrations`);
  const row = page.getByRole("row").filter({ hasText: "Failed" });
  await expect(row).toContainText("1 of 12 tries");
  await expect(row).toContainText(
    `The token can't create issues in ${github.name}/shop. Give it Issues: Read and write.`,
  );
  await expect(row.getByRole("button", { name: "Retry" })).toBeVisible();
});

test("the session's Retry ticket also sends what is waiting for a later try @local", async ({
  owner,
}) => {
  const { page, org, user } = owner;
  const linear = provider("linear");
  const { github, project, log } = await setUp(owner, linear);
  await github.fail(403, 1, ...LIMITED);
  await linear.fail(422, 3); // Linear gives up after three quick tries: the ticket has failed
  const id = await record(project, { url: `${ORIGIN}/pay`, transcript: SAID });
  await expect
    .poll(
      async () =>
        (await call(`/orgs/${org.id}/sessions/${id}`, { token: user.token }))
          .ticketStatus,
      { timeout: 30_000 },
    )
    .toBe("failed");
  expect((await log()).find((r) => r.kind === "github")?.status).toBe(
    "pending",
  );

  await page.goto(`${owner.dash}/sessions/${id}`);
  const failed = page
    .getByRole("alert")
    .filter({ hasText: "The ticket could not be created" });
  await act.click(failed.getByRole("button", { name: "Retry ticket" }));
  await expect(page.getByText("Queued for 2 destinations")).toBeVisible();
  await expect.poll(async () => (await github.issues()).length).toBe(1);
  await expect.poll(async () => (await linear.issues()).length).toBe(1);
});
