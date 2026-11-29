import { act } from "../support/act";
import { createOrg, createProject, record } from "../support/api";
import { expect, test } from "../support/fixtures";
import { replay } from "../support/rrweb";

/** The UX fixes of .audit/ux-report.md that no other spec already covers. */

const ORIGIN = "https://shop.test";

test.describe("a first visit, with no saved theme, on each OS setting", () => {
  for (const [scheme, blue] of [
    ["light", "rgb(12, 102, 228)"],
    ["dark", "rgb(87, 157, 255)"],
  ] as const) {
    test.describe(scheme, () => {
      test.use({ colorScheme: scheme });
      test(`the sign-in page has its colours on a ${scheme} OS`, async ({
        page,
      }) => {
        await page.goto("/login");
        await expect(
          page.getByRole("button", { name: "Sign in", exact: true }),
        ).toHaveCSS("background-color", blue);
      });
    });
  }
});

test("the landing page has a way in, and the sign-in page a way to the waitlist and to see the password", async ({
  page,
}) => {
  await page.goto("/");
  await page.locator("header").getByRole("link", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(
    page.getByRole("link", { name: "Join the waitlist" }),
  ).toHaveAttribute("href", "/#waitlist");
  const password = page.locator("#demo-password");
  await act.click(page.getByRole("button", { name: "Show password" }));
  await expect(password).toHaveAttribute("type", "text");
  await page.getByRole("button", { name: "Hide password" }).click();
  await expect(password).toHaveAttribute("type", "password");
});

test("the icons browsers and phones ask for by name are there", async ({
  request,
}) => {
  for (const [path, type] of [
    ["/favicon.ico", /^image\/(x-icon|vnd\.microsoft\.icon)/],
    ["/apple-touch-icon.png", /^image\/png/],
  ] as const) {
    const response = await request.get(path);
    expect(response.status(), path).toBe(200);
    expect(response.headers()["content-type"], path).toMatch(type);
    expect((await response.body()).length, path).toBeGreaterThan(100);
  }
});

test("/dashboard opens the organisation you used last", async ({ owner }) => {
  const { page } = owner;
  const second = await createOrg(owner.user.token, `${owner.org.name}-second`);
  await page.goto(`/dashboard/${second.id}`);
  await expect
    .poll(() => page.evaluate(() => document.cookie))
    .toContain(`sb_last_org=${second.id}`);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(`/dashboard/${second.id}`);
});

test("settings link to API tokens, and the breadcrumbs say where you are", async ({
  owner,
}) => {
  const { page, org, dash } = owner;
  const crumbs = page
    .getByRole("navigation", { name: "Breadcrumb" })
    .getByRole("listitem");
  await page.goto(`${dash}/settings`);
  await page.getByRole("link", { name: "Manage tokens" }).click();
  await expect(page).toHaveURL(`${dash}/settings/tokens`);
  await expect(crumbs).toHaveText([org.name, "Settings", "API tokens"]);

  const project = await createProject(owner.user.token, org.id, "Shop", [
    ORIGIN,
  ]);
  await page.goto(`${dash}/projects/${project.id}/integrations`);
  await expect(crumbs).toHaveText([
    org.name,
    "Projects",
    "Shop",
    "Integrations",
  ]);
  await expect(crumbs.nth(2).getByRole("link")).toHaveAttribute(
    "href",
    `${dash}/projects/${project.id}`,
  );
});

test("the search box shows what was searched, and the / key focuses it", async ({
  owner,
}) => {
  const { page, dash } = owner;
  await page.goto(`${dash}/sessions?q=olga`);
  const search = page.getByRole("searchbox", { name: "Search sessions" });
  await expect(search).toHaveValue("olga");
  await page.locator("main").click({ position: { x: 4, y: 4 } });
  await page.keyboard.press("/");
  await expect(search).toBeFocused();
});

test.describe("a session in a project with nothing connected", () => {
  test("is named and summarised when it ends, and the list shows it", async ({
    owner,
  }) => {
    const { page, org, user, dash } = owner;
    const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
    const id = await record(project, {
      url: `${ORIGIN}/checkout`,
      userId: "dana",
      transcript: [
        {
          role: "user",
          text: "The pay button does nothing when I click it",
          at: 1000,
        },
      ],
    });
    await page.goto(`${dash}/sessions/${id}`);
    // Summarised in the background of the request that ended it: the title replaces the plain name by itself.
    await expect(page.getByRole("heading", { level: 1 })).not.toHaveText(
      "Recorded session",
    );
    await page.getByRole("tab", { name: "Summary" }).click();
    await expect(
      page.getByRole("heading", { name: "Summary", exact: true }),
    ).toBeVisible();
    await expect(page.getByRole("list", { name: "Report" })).toBeVisible(); // severity, area, how often

    await page.goto(`${dash}/sessions`);
    const row = page
      .getByRole("row")
      .filter({ has: page.locator(`a[href$="/sessions/${id}"]`) });
    await expect(row.getByRole("link")).not.toHaveText("Recorded session");
    await expect(row).toContainText(/Low|Medium|High|Critical/i);
  });
});

test("at 1440x900 the player, the title and the first transcript line are on the first screen, and a line moves the player, not the page @local", async ({
  owner,
}) => {
  const { page, org, user, dash } = owner;
  await page.setViewportSize({ width: 1440, height: 900 });
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  const id = await record(project, {
    url: `${ORIGIN}/checkout`,
    events: replay(Date.now()),
    transcript: [
      { role: "agent", text: "What problem are you running into?", at: 300 },
      {
        role: "user",
        text: "The pay button fails with a server error",
        at: 1200,
      },
    ],
  });
  await page.goto(`${dash}/sessions/${id}`);

  const inView = async (target: ReturnType<typeof page.locator>) => {
    const box = (await target.boundingBox())!;
    return box.y >= 0 && box.y + box.height <= 900;
  };
  const line = page
    .getByRole("list", { name: "Transcript" })
    .getByRole("button")
    .first();
  expect(await inView(page.getByRole("group", { name: /^Player/ }))).toBe(true);
  expect(await inView(page.getByRole("heading", { level: 1 }))).toBe(true);
  expect(await inView(line)).toBe(true);

  // A line plays from there (and the page stays where it is) ...
  await act.click(line);
  expect(await page.evaluate(() => scrollY)).toBe(0);
  await expect(line).toHaveAttribute("aria-current", "true");
  await expect(
    page.getByRole("button", { name: "Pause replay" }),
  ).toBeVisible();

  // ... and with the picture in focus, Space pauses and plays again.
  await page.getByRole("group", { name: /^Player/ }).focus();
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Play replay" })).toBeVisible();
  await page.keyboard.press("Space");
  await expect(
    page.getByRole("button", { name: "Pause replay" }),
  ).toBeVisible();
});

test("the sessions list is dense on a desk and cards on a phone, and neither scrolls sideways @local", async ({
  owner,
}) => {
  const { page, org, user, dash } = owner;
  const project = await createProject(
    user.token,
    org.id,
    "Shop with a name that is long and does not break anywhere",
    [ORIGIN],
  );
  await record(project, { url: `${ORIGIN}/a`, userId: "ann" });
  await record(project, { url: `${ORIGIN}/b`, userId: "bob" });

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(`${dash}/sessions`);
  await expect(page.locator("tbody tr")).toHaveCount(2);
  // A row is 44 px. Measured until it holds: the list may swap its loading skeleton for rows a moment later.
  const rowHeight = () =>
    page
      .locator("tbody tr")
      .first()
      .evaluate((el) => Math.round(el.getBoundingClientRect().height));
  await expect.poll(rowHeight).toBeGreaterThanOrEqual(43);
  expect(await rowHeight()).toBeLessThanOrEqual(46);
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    )
    .toBeLessThanOrEqual(0);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator("table")).toBeHidden();
  await expect(page.locator("ul.sm\\:hidden > li")).toHaveCount(2);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(0);
});

test("with nothing connected the integrations page offers each way in, and says where to find the key", async ({
  owner,
}) => {
  const { page, org, user, dash } = owner;
  const project = await createProject(user.token, org.id, "Shop", [ORIGIN]);
  await page.goto(`${dash}/projects/${project.id}/integrations`);
  await expect(
    page.getByRole("heading", { name: "Nothing connected yet." }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Back to project" })).toHaveCount(
    0,
  );

  // With no connection yet the dialog connects one right there, and says where to find the key.
  await act.click(page.getByRole("button", { name: "Add Linear destination" }));
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByRole("link", { name: /Where do I find this/ }),
  ).toHaveAttribute("href", /linear\.app/);
  await dialog.getByLabel("API key").fill("lin_api_not_a_real_key");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
});

test.describe("the widget names what stopped it", () => {
  const denied =
    (what: "getDisplayMedia" | "getUserMedia") => (name: string) => {
      (navigator.mediaDevices as unknown as Record<string, unknown>)[name] =
        () => Promise.reject(new DOMException("refused", "NotAllowedError"));
    };
  for (const [what, message] of [
    [
      "getDisplayMedia",
      "You didn't share the tab. Click Start recording and choose “This tab”.",
    ],
    [
      "getUserMedia",
      "Microphone is blocked. Click the icon at the left of the address bar, allow the microphone, then try again.",
    ],
  ] as const) {
    test(`a refused ${what === "getDisplayMedia" ? "tab share" : "microphone"} says so and what to do @local`, async ({
      owner,
      reporter,
      site,
    }) => {
      const project = await createProject(
        owner.user.token,
        owner.org.id,
        "Acme",
        [site.origin],
      );
      site.key = project.publicKey;
      await reporter.addInitScript(denied(what), what);
      await reporter.goto(site.origin);
      await reporter.getByRole("button", { name: "Report a problem" }).click();
      await expect(reporter.getByText("What is recorded?")).toBeVisible();
      await reporter.getByRole("button", { name: "Start recording" }).click();
      await expect(reporter.getByRole("alert")).toHaveText(message);
      await expect(
        reporter.getByRole("button", { name: "Start recording" }),
      ).toBeEnabled();
    });
  }
});
