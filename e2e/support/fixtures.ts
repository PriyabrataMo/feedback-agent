import {
  test as base,
  expect,
  type BrowserContext,
  type Page,
} from "@playwright/test";
import { orgFor, signIn, type Org, type User } from "./api";
import { TestDb } from "./db";
import { BASE_URL, SESSION_COOKIE } from "./env";
import { mockMedia } from "./media";
import { customerSite } from "./site";
import { receiver, type Receiver } from "./webhook";

export { expect };

export type Owner = {
  /** A page already signed in as `user`. */
  page: Page;
  user: User;
  org: Org;
  /** `/dashboard/<org id>` */
  dash: string;
};

/**
 * `owner`: an account that owns an organisation of its own, and a browser signed in as it. The session is
 * made through the API and handed to the browser as the cookie the app sets, so only the sign-in specs
 * pay for the sign-in form. A test that needs no account just uses `page`.
 */
export const test = base.extend<
  {
    owner: Owner;
    as: (user: User) => Promise<Page>;
    hook: Receiver;
    site: Awaited<ReturnType<typeof customerSite>>;
    reporter: Page;
  },
  { db: TestDb }
>({
  /** A customer's page on this machine, with the Showbug snippet on it. Its `key` is set by the test. */
  site: async ({}, use) => {
    const site = await customerSite();
    await use(site);
    await site.close();
  },
  /** A visitor of a customer's page: a browser with a tab to share and a microphone (both stand-ins). */
  reporter: async ({ browser }, use) => {
    const context = await browser.newContext({ baseURL: BASE_URL });
    await context.addInitScript(mockMedia);
    await use(await context.newPage());
    await context.close();
  },
  /** A webhook endpoint on this machine, for the API to call. */
  hook: async ({}, use) => {
    const hook = await receiver();
    await use(hook);
    await hook.close();
  },
  /** A second browser, signed in as someone else (an invitee, a member). Closed when the test ends. */
  as: async ({ browser }, use) => {
    const contexts: BrowserContext[] = [];
    await use(async (user) => {
      const context = await browser.newContext({ baseURL: BASE_URL });
      contexts.push(context);
      await context.addCookies([
        { name: SESSION_COOKIE, value: user.token, url: BASE_URL },
      ]);
      return context.newPage();
    });
    await Promise.all(contexts.map((context) => context.close()));
  },
  db: [
    async ({}, use) => {
      const db = new TestDb();
      await use(db);
      await db.close();
    },
    { scope: "worker" },
  ],
  owner: async ({ context }, use) => {
    const user = await signIn("owner");
    const org = await orgFor(user);
    await context.addCookies([
      { name: SESSION_COOKIE, value: user.token, url: BASE_URL },
    ]);
    await context.grantPermissions(["clipboard-read", "clipboard-write"], {
      origin: BASE_URL,
    });
    await use({
      page: await context.newPage(),
      user,
      org,
      dash: `/dashboard/${org.id}`,
    });
  },
});
