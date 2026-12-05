import {
  ApiError,
  addMember,
  call,
  createProject,
  record,
  SAID,
  signIn,
  type Org,
  type Project,
  type Role,
  type User,
} from "../support/api";
import { BASE_URL } from "../support/env";
import { expect, test, type Owner } from "../support/fixtures";
import type { Locator, Page } from "@playwright/test";

/**
 * What each role sees in the dashboard, and that what is hidden is also refused. The rules are those of
 * docs/access-control.md (apps/api/tests/access_matrix.py runs every route); this is the same policy seen from
 * the screen. A control is listed once, with the least role that gets it: every lower role must not see it, and
 * every role from there up must.
 */

const RANK: Record<Role, number> = { viewer: 0, member: 1, admin: 2, owner: 3 };
const ROLES = ["owner", "admin", "member", "viewer"] as const;

type World = {
  org: Org;
  project: Project;
  sessionId: string;
  people: Record<Role, User>;
  pages: Record<PageName, string>;
};
type PageName =
  | "home"
  | "sessions"
  | "session"
  | "members"
  | "settings"
  | "tokens"
  | "usage"
  | "notifications"
  | "connections"
  | "project"
  | "integrations";

const PENDING = "qa-pending-invite@example.test";
const TOKEN_NAME = "qa-ci-token";

/** An organisation with one of everything a role could be shown, and a person of each role. */
async function seed(owner: Owner): Promise<World> {
  const { org, user } = owner;
  const token = user.token;
  const project = await createProject(token, org.id, "Checkout", [
    "https://shop.example",
  ]);
  const sessionId = await record(project, { transcript: SAID });
  const integrations = `/orgs/${org.id}/projects/${project.id}/integrations`;
  await call(`${integrations}/webhook`, {
    token,
    method: "POST",
    body: { url: "https://hooks.example/in", events: ["session.completed"] },
  });
  await call(`/orgs/${org.id}/invites`, {
    token,
    method: "POST",
    body: { email: PENDING, role: "member" },
  });
  await call(`/orgs/${org.id}/tokens`, {
    token,
    method: "POST",
    body: { name: TOKEN_NAME, scopes: ["projects:read"] },
  });
  const people = {
    owner: user,
    admin: await addMember(user, org.id, "admin"),
    member: await addMember(user, org.id, "member"),
    viewer: await addMember(user, org.id, "viewer"),
  };
  const base = `/dashboard/${org.id}`;
  return {
    org,
    project,
    sessionId,
    people,
    pages: {
      home: base,
      sessions: `${base}/sessions`,
      session: `${base}/sessions/${sessionId}`,
      members: `${base}/members`,
      settings: `${base}/settings`,
      tokens: `${base}/settings/tokens`,
      usage: `${base}/settings/usage`,
      notifications: `${base}/settings/notifications`,
      connections: `${base}/settings/integrations`,
      project: `${base}/projects/${project.id}`,
      integrations: `${base}/projects/${project.id}/integrations`,
    },
  };
}

type Control = {
  page: PageName;
  /** What it is, for the failure message. */
  what: string;
  find: (page: Page) => Locator;
  /** The least role that sees it. */
  from: Role;
  /** Shown to everyone, but only usable from `from` up (a disabled field below it). */
  disabledBelow?: boolean;
};

const button = (name: string | RegExp) => (page: Page) =>
  page.getByRole("main").getByRole("button", { name, exact: true }).first();
const heading = (name: string | RegExp) => (page: Page) =>
  page.getByRole("main").getByRole("heading", { name });

const CONTROLS: Control[] = [
  // Projects
  {
    page: "home",
    what: "New project",
    find: button("New project"),
    from: "admin",
  },
  // Sessions: bulk triage
  {
    page: "sessions",
    what: "the checkbox that selects sessions for bulk triage",
    find: (page) =>
      page.getByRole("checkbox", { name: "Select every session shown" }),
    from: "member",
  },
  // One session
  {
    page: "session",
    what: "Delete session",
    find: button("Delete session"),
    from: "admin",
  },
  {
    page: "session",
    what: "the triage state menu",
    find: button(/^State: /),
    from: "member",
  },
  {
    page: "session",
    what: "Assign to me",
    find: button("Assign to me"),
    from: "member",
  },
  { page: "session", what: "Resolve", find: button("Resolve"), from: "member" },
  // Members
  {
    page: "members",
    what: "the invite form",
    find: heading("Invite someone"),
    from: "admin",
  },
  {
    page: "members",
    what: "Send invite",
    find: button("Send invite"),
    from: "admin",
  },
  {
    page: "members",
    what: "the invites list",
    find: heading(/^Invites \(/),
    from: "admin",
  },
  {
    page: "members",
    what: "the address of someone who was invited and has not joined",
    find: (page) => page.getByText(PENDING).first(),
    from: "admin",
  },
  {
    page: "members",
    what: "a member's role menu",
    find: (page) => page.getByRole("combobox", { name: "Role of QA viewer" }),
    from: "admin",
  },
  { page: "members", what: "Remove", find: button("Remove"), from: "admin" },
  // Settings
  {
    page: "settings",
    what: "the organisation's name",
    find: (page) => page.getByLabel("Organisation name"),
    from: "admin",
    disabledBelow: true,
  },
  {
    page: "settings",
    what: "Data retention",
    find: heading("Data retention"),
    from: "admin",
  },
  {
    page: "settings",
    what: "the retention choice",
    find: (page) => page.getByLabel("Keep sessions for"),
    from: "owner",
  },
  {
    page: "settings",
    what: "API tokens",
    find: heading("API tokens"),
    from: "admin",
  },
  {
    page: "settings",
    what: "the audit log",
    find: heading("Audit log"),
    from: "admin",
  },
  {
    page: "settings",
    what: "Plan and usage",
    find: heading("Plan and usage"),
    from: "admin",
  },
  {
    page: "settings",
    what: "Delete organisation",
    find: heading("Delete organisation"),
    from: "owner",
  },
  {
    page: "settings",
    what: "Leave organisation",
    find: button("Leave organisation"),
    from: "viewer",
  },
  // API tokens
  {
    page: "tokens",
    what: "Create token",
    find: button("Create token"),
    from: "admin",
  },
  {
    page: "tokens",
    what: "the name of an API token",
    find: (page) => page.getByText(TOKEN_NAME).first(),
    from: "admin",
  },
  // Plan and usage
  {
    page: "usage",
    what: "this period's figures",
    find: heading("This period"),
    from: "admin",
  },
  {
    page: "usage",
    what: "each project's share",
    find: heading("By project"),
    from: "admin",
  },
  // Notifications: only admins and owners are emailed about failing integrations
  {
    page: "notifications",
    what: "the failing-integrations email switch",
    find: (page) => page.getByLabel("Integrations that stop delivering"),
    from: "admin",
  },
  {
    page: "notifications",
    what: "the mentions email switch",
    find: (page) => page.getByLabel("Mentions in comments"),
    from: "viewer",
  },
  // Connections
  {
    page: "connections",
    what: "Connect Linear",
    find: button("Connect Linear"),
    from: "admin",
  },
  {
    page: "connections",
    what: "Use an API key",
    find: button("Use an API key"),
    from: "admin",
  },
  // A project
  {
    page: "project",
    what: "Create key",
    find: button("Create key"),
    from: "admin",
  },
  {
    page: "project",
    what: "Revoke (a key)",
    find: button("Revoke"),
    from: "admin",
  },
  {
    page: "project",
    what: "Save changes",
    find: button("Save changes"),
    from: "admin",
  },
  {
    page: "project",
    what: "Pause project",
    find: button("Pause project"),
    from: "admin",
  },
  {
    page: "project",
    what: "the allowed origins",
    find: (page) => page.getByLabel("Allowed origins"),
    from: "admin",
    disabledBelow: true,
  },
  // A project's integrations
  {
    page: "integrations",
    what: "Add webhook",
    find: button("Add webhook"),
    from: "admin",
  },
  {
    page: "integrations",
    what: "Send test event",
    find: button("Send test event"),
    from: "admin",
  },
  {
    page: "integrations",
    what: "Rotate secret",
    find: button("Rotate secret"),
    from: "admin",
  },
  {
    page: "integrations",
    what: "Remove",
    find: button("Remove"),
    from: "admin",
  },
];

/**
 * Something every role is shown on the page once its data has arrived. Waited for first: "hidden" is true of
 * anything on a page that has not finished loading.
 */
const LOADED: Record<PageName, (page: Page) => Locator> = {
  home: (page) =>
    page.getByRole("main").getByRole("heading", { name: "Checkout" }),
  sessions: (page) =>
    page
      .getByRole("main")
      .getByRole("link", { name: /The pay button does nothing/ })
      .first(),
  session: (page) =>
    page.getByRole("main").getByRole("button", { name: "Copy link" }),
  members: (page) =>
    page.getByRole("main").getByRole("heading", { name: "People (4)" }),
  settings: (page) =>
    page.getByRole("main").getByRole("button", { name: "Leave organisation" }),
  tokens: (page) =>
    page
      .getByRole("main")
      .getByRole("heading", { name: "API tokens", level: 1 }),
  usage: (page) =>
    page.getByRole("main").getByRole("heading", { name: "Usage", level: 1 }),
  notifications: (page) => page.getByLabel("Every new report"),
  connections: (page) =>
    page.getByRole("main").getByRole("heading", { name: "Connections" }),
  project: (page) => page.getByRole("main").getByLabel("Allowed origins"),
  integrations: (page) =>
    page.getByRole("main").getByRole("heading", { name: "Delivery log" }),
};

/** What a role below the gate is told, so a missing control is not a mystery. */
const EXPLAINED: { page: PageName; below: Role; text: string | RegExp }[] = [
  {
    page: "tokens",
    below: "admin",
    text: "Only owners and admins can manage API tokens",
  },
  {
    page: "usage",
    below: "admin",
    text: "Only owners and admins see usage",
  },
  {
    page: "project",
    below: "admin",
    text: "Only admins and owners can change project settings.",
  },
];

for (const role of ROLES) {
  test(`as ${role}: the controls of that role are shown, and no others @local`, async ({
    owner,
    as,
  }) => {
    test.setTimeout(120_000);
    const world = await seed(owner);
    const page = role === "owner" ? owner.page : await as(world.people[role]);

    for (const name of Object.keys(world.pages) as PageName[]) {
      await test.step(name, async () => {
        await page.goto(world.pages[name]);
        // Every role is a member: the page is theirs to read, with the navigation of the organisation.
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expect(page.getByText("Page not found")).toBeHidden();
        await expect(LOADED[name](page)).toBeVisible();
        await page.waitForLoadState("networkidle");
        const nav = page.getByRole("navigation", { name: "Organisation" });
        for (const link of [
          "Projects",
          "Sessions",
          "Insights",
          "Members",
          "Settings",
        ])
          await expect(
            nav.getByRole("link", { name: link, exact: true }),
          ).toBeVisible();

        for (const control of CONTROLS.filter((c) => c.page === name)) {
          const target = control.find(page);
          const allowed = RANK[role] >= RANK[control.from];
          const message = `${control.what}, for a ${role}`;
          if (control.disabledBelow) {
            await expect(target, message).toBeVisible();
            if (allowed) await expect(target, message).toBeEnabled();
            else await expect(target, message).toBeDisabled();
          } else if (allowed) {
            await expect(target, message).toBeVisible();
          } else {
            await expect(target, message).toBeHidden();
          }
        }
        for (const note of EXPLAINED.filter((n) => n.page === name)) {
          const told = page.getByRole("main").getByText(note.text);
          if (RANK[role] < RANK[note.below]) await expect(told).toBeVisible();
          else await expect(told).toBeHidden();
        }
      });
    }

    await test.step("the role is shown, and only an owner can hand out ownership", async () => {
      await expect(
        page.getByRole("button", {
          name: new RegExp(`${world.org.name}\\s*${role}`, "i"),
        }),
      ).toBeVisible();
      if (RANK[role] >= RANK.admin) {
        await page.goto(world.pages.members);
        // Both menus that hand out a role: the invite form's, and a member's own.
        for (const menu of [
          page.locator("#invite-role"),
          page.getByRole("combobox", { name: "Role of QA viewer" }),
        ]) {
          await expect(menu).toBeEnabled();
          await expect(menu.locator("option")).toHaveText(
            role === "owner"
              ? ["Viewer", "Member", "Admin", "Owner"]
              : ["Viewer", "Member", "Admin"],
          );
        }
      }
    });
  });
}

test("someone who is not a member sees none of an organisation, on any page @local", async ({
  owner,
  as,
}) => {
  const world = await seed(owner);
  const outsider = await signIn("outsider");
  const page = await as(outsider);
  const theirs = [
    world.org.name,
    "Checkout",
    "The pay button does nothing",
    PENDING,
  ];

  for (const [name, url] of Object.entries(world.pages)) {
    await test.step(name, async () => {
      await page.goto(url);
      await expect(
        page.getByRole("heading", { name: "Page not found" }),
      ).toBeVisible();
      for (const text of theirs)
        await expect(page.getByText(text)).toHaveCount(0);
    });
  }

  await test.step("the browser's own reads are refused the same way", async () => {
    // What the dashboard's pages fetch for themselves, with this person's session cookie.
    for (const path of [
      `/api/bff/v1/orgs/${world.org.id}/projects`,
      `/api/bff/v1/orgs/${world.org.id}/sessions`,
      `/api/bff/v1/orgs/${world.org.id}/members`,
      `/api/bff/orgs/${world.org.id}/sessions/${world.sessionId}/events`,
      `/api/bff/orgs/${world.org.id}/sessions/${world.sessionId}/media`,
    ]) {
      const response = await page.request.get(`${BASE_URL}${path}`);
      expect(response.status(), path).toBe(404);
      expect(await response.text(), path).not.toContain("Checkout");
    }
  });

  await test.step("and signed out, nothing is read at all", async () => {
    await page.context().clearCookies();
    const response = await page.request.get(
      `${BASE_URL}/api/bff/v1/orgs/${world.org.id}/projects`,
    );
    expect(response.status()).toBe(401);
    await page.goto(world.pages.home);
    await expect(page).toHaveURL(/\/login\?next=/);
  });
});

/** The status the API answers a request with, and its error code. */
async function refusal(
  path: string,
  init: Parameters<typeof call>[1],
): Promise<string> {
  try {
    await call(path, init);
    return "allowed";
  } catch (error) {
    if (!(error instanceof ApiError)) throw error;
    return `${error.status} ${error.body?.error?.code}`;
  }
}

test("what a role is not shown is also refused when asked for directly @local", async ({
  owner,
}) => {
  const world = await seed(owner);
  const { org, project, sessionId, people } = world;
  const o = `/orgs/${org.id}`;
  const p = `${o}/projects/${project.id}`;

  // Each hidden action, the least role that may do it, and the request the hidden control would have sent.
  const actions: {
    what: string;
    from: Role;
    path: string;
    init: Parameters<typeof call>[1];
    refused?: string;
  }[] = [
    {
      what: "triage a session",
      from: "member",
      path: `${o}/sessions/${sessionId}`,
      init: { method: "PATCH", body: { priority: "high" } },
    },
    {
      what: "comment",
      from: "member",
      path: `${o}/sessions/${sessionId}/comments`,
      init: { method: "POST", body: { body: "Seen it" } },
    },
    {
      what: "save a view",
      from: "member",
      path: `${o}/views`,
      init: { method: "POST", body: { name: "Mine", filter: {} } },
    },
    {
      what: "create a project",
      from: "admin",
      path: `${o}/projects`,
      init: { method: "POST", body: { name: "Planted" } },
    },
    {
      what: "change a project",
      from: "admin",
      path: p,
      init: { method: "PATCH", body: { reviewRequired: true } },
    },
    {
      what: "create a key",
      from: "admin",
      path: `${p}/keys`,
      init: { method: "POST", body: { label: "planted" } },
    },
    {
      what: "add a webhook",
      from: "admin",
      path: `${p}/integrations/webhook`,
      init: { method: "POST", body: { url: "https://hooks.example/planted" } },
    },
    {
      what: "invite someone",
      from: "admin",
      path: `${o}/invites`,
      init: {
        method: "POST",
        body: { email: "qa-planted@example.test", role: "viewer" },
      },
    },
    { what: "read the invites", from: "admin", path: `${o}/invites`, init: {} },
    { what: "read the audit log", from: "admin", path: `${o}/audit`, init: {} },
    { what: "list API tokens", from: "admin", path: `${o}/tokens`, init: {} },
    { what: "read the usage", from: "admin", path: `${o}/usage`, init: {} },
    {
      what: "create an API token",
      from: "admin",
      path: `${o}/tokens`,
      init: { method: "POST", body: { name: "planted", scopes: ["org:read"] } },
    },
    {
      what: "rename the organisation",
      from: "admin",
      path: o,
      init: { method: "PATCH", body: { name: `${org.name} x` } },
    },
    {
      what: "read the retention",
      from: "admin",
      path: `${o}/retention`,
      init: {},
    },
    {
      what: "choose the retention",
      from: "owner",
      path: `${o}/retention`,
      init: { method: "PUT", body: { days: 30 } },
    },
    {
      what: "make someone an owner",
      from: "owner",
      path: `${o}/members/${people.viewer.id}`,
      init: { method: "PATCH", body: { role: "owner" } },
      refused: "403 owner_required",
    },
    {
      what: "invite an owner",
      from: "owner",
      path: `${o}/invites`,
      init: {
        method: "POST",
        body: { email: "qa-planted-owner@example.test", role: "owner" },
      },
      refused: "403 owner_required",
    },
  ];

  const before = await call(`${o}/audit`, { token: people.owner.token });
  for (const action of actions) {
    for (const role of ROLES) {
      if (RANK[role] >= RANK[action.from]) continue;
      const got = await refusal(action.path, {
        ...action.init,
        token: people[role].token,
      });
      // An admin passes the gate of an owner-only rule and is told an owner is needed; anyone lower is just refused.
      const want =
        role === "admin" && action.refused ? action.refused : "403 forbidden";
      expect(got, `${action.what}, as a ${role}`).toBe(want);
    }
  }
  // Nothing was written by any of it: the audit log, which records every change, has not grown.
  const after = await call(`${o}/audit`, { token: people.owner.token });
  expect(after.events.length).toBe(before.events.length);
  expect(
    (await call(`${o}/projects`, { token: people.owner.token })).projects,
  ).toHaveLength(1);

  // And the least role that may, can: the refusals above are about the role, not about the request.
  for (const action of actions.filter(
    (a) => a.from !== "owner" && a.init?.method,
  )) {
    if (action.what === "rename the organisation") continue; // kept for last: the fixtures use the name
    const got = await refusal(action.path, {
      ...action.init,
      token: people[action.from].token,
    });
    expect(got, `${action.what}, as a ${action.from}`).toBe("allowed");
  }
});

test("deleting a session and the organisation is for the roles that see the button @local", async ({
  owner,
}) => {
  const world = await seed(owner);
  const { org, sessionId, people } = world;
  const o = `/orgs/${org.id}`;
  for (const role of ["viewer", "member"] as const) {
    expect(
      await refusal(`${o}/sessions/${sessionId}`, {
        method: "DELETE",
        token: people[role].token,
      }),
    ).toBe("403 forbidden");
  }
  for (const role of ["viewer", "member", "admin"] as const) {
    expect(
      await refusal(o, {
        method: "DELETE",
        body: { confirm: "x" },
        token: people[role].token,
      }),
      role,
    ).toBe("403 forbidden");
  }
  // Still there for everyone.
  const session = await call(`${o}/sessions/${sessionId}`, {
    token: people.viewer.token,
  });
  expect(session.id).toBe(sessionId);
  expect(
    await refusal(`${o}/sessions/${sessionId}`, {
      method: "DELETE",
      token: people.admin.token,
    }),
  ).toBe("allowed");
  expect(
    await refusal(`${o}/sessions/${sessionId}`, { token: people.viewer.token }),
  ).toBe("404 not_found");
});
