# End-to-end tests

Playwright (Chromium) drives the real dashboard, the real widget and the real API, so the golden flows keep working.
Every pull request runs them (`.github/workflows/e2e.yml`).

| Spec                             | What it covers                                                                                                                                                                                                                                                                                                      |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `auth.spec.ts`                   | Demo sign-in and sign-out, a wrong password, the redirect from a private page, the organisation switcher                                                                                                                                                                                                            |
| `projects.spec.ts`               | Create a project, the snippet and its copy button, edit allowed origins, create and revoke a key                                                                                                                                                                                                                    |
| `members.spec.ts`                | Invite (the status moves to Sent, then Accepted), change a role, remove, resend and revoke an invite, role limits                                                                                                                                                                                                   |
| `roles.spec.ts`                  | What an owner, admin, member and viewer see on every dashboard page (nav, settings sections, destructive buttons, invite and role controls, keys, API tokens, retention, audit log); a non-member sees nothing; every hidden action is refused by the API (`docs/access-control.md`)                                |
| `sessions-filters.spec.ts`       | The Sessions list: every filter, search, sort, Clear, Back and Forward, links with filters, and a regression test for a filter that waits on the API. Abandoned sessions are written straight into the database (`support/db.ts`)                                                                                   |
| `sessions-scale.spec.ts`         | The list at scale: 50 at a time, Load more and the total, oldest first, search and filters past the loaded rows, search keeping the filters                                                                                                                                                                         |
| `triage.spec.ts`                 | Triage: state, priority and assignee on a session (menus and keys), bulk from the list, the triage filters, the inbox counts, saved views (save, open, rename, share, delete), the command menu, `?` and `g s`. Checked in the API and the audit log                                                                |
| `hydration.spec.ts`              | Forms and choices rendered on the server stay disabled until the page is interactive: sign-in, settings, the landing form                                                                                                                                                                                           |
| `session-detail.spec.ts`         | Replay, transcript click-to-seek, the console and network tabs, the ticket panel, empty states, another organisation's session                                                                                                                                                                                      |
| `integrations.spec.ts`           | Add a webhook, a signed test event, deliveries in the log, a failed delivery and its Retry, pause and remove                                                                                                                                                                                                        |
| `connections.spec.ts`            | Linear and GitHub connected once per organisation, destinations per project, test, deliver, retry, a missed session, disconnect, a pause holds                                                                                                                                                                      |
| `settings.spec.ts`               | The audit log, rename, the last owner cannot leave, API tokens (shown once, work, revoke)                                                                                                                                                                                                                           |
| `org-lifecycle.spec.ts`          | Data retention (the six choices, the custom state an operator set, the confirm before lowering, who sees it) and deleting an organisation: the slug check, the landing page                                                                                                                                         |
| `docs.spec.ts`                   | Every page of the docs navigation loads, and the logo goes to the dashboard                                                                                                                                                                                                                                         |
| `content.spec.ts`                | Blog, comparison and use-case pages: title, canonical, JSON-LD, OG image, sitemap entry, real 404s, landing and footer links, axe light and dark                                                                                                                                                                    |
| `ux.spec.ts`                     | Theme on a first visit, ways in, the last organisation, breadcrumbs, search, titles and summaries, the player layout, dense rows and phone cards, more                                                                                                                                                              |
| `a11y.spec.ts`                   | axe (WCAG 2.2 AA, light and dark) on the main pages, failing on anything serious or critical; focus after a failed form, in dialogs, on cards; names that match what is shown, the sessions count read out                                                                                                          |
| `widget.spec.ts`                 | The widget on a customer's page: record, upload, end, and the session appears in the dashboard with its replay, video, transcript and masked card number                                                                                                                                                            |
| `waitlist.spec.ts`               | The landing page's waitlist form: a sign-up, and a sign-up with pilot details, each read back from the waitlist database (the form is refused in the browser for a bad address, and nothing is posted)                                                                                                              |
| `connections-oauth.spec.ts`      | Linear OAuth against the fake: Connect Linear, the redirect back, the PKCE verifier the token endpoint received, a replayed link refused, a test / the pickers / a delivery with an expired access token (refreshed, single-use refresh token), disconnect revokes the grant                                        |
| `connections-github-app.spec.ts` | The GitHub App against the fake: Install GitHub App, the setup redirect checked with GitHub, a refused code, a report sent with an installation token (minted with the App's id), and the App's signed webhook (forged one refused, suspend, unsuspend, uninstall)                                                  |
| `session-delete.spec.ts`         | Delete session from its page: Cancel deletes nothing, Confirm removes the rows, replay, media files, delivery log and the session's page, keeps its neighbour, leaves an audit event; a member has no button and the API answers 403                                                                                |
| `onboarding.spec.ts`             | The org home's getting-started checklist: from an empty organisation, create a project, the snippet with its key, a real report ticking steps 2 and 3 with no reload, Linear connected from step 4, the first issue linked, dismiss and hide; a member never sees it; the empty sessions list points at the snippet |
| `sdk-guards.spec.ts`             | On the wire, as the widget calls: a project's hourly session cap and per-address cap (429 `rate_limited`, `ip_limited`), and the realtime relay's guards (not an offer, a second call, no such session, an ended session)                                                                                           |
| `table-overflow.spec.ts`         | Long titles, paths, names and addresses stay inside their cells (truncated with a tooltip, nothing drawn over the next column, no table wider than its card) in Sessions (also `?triage=new`), Members, invites, the delivery log, the audit log and Insights, at 1024 to 1920 px, light and dark                   |
| `usage.spec.ts`                  | The Usage page, light and dark: the 85% banner on the dashboard and its link, the plan, the meters (amber at 80%), the trend and its table, each project, CSV export, last month, 1024 px; a member sees neither and the API refuses them. The rollup is seeded (`support/db.ts`)                                   |

### Not exercised end to end

These have API tests (`apps/api/tests`) but no browser test, or only part of one, so a pass here says nothing about the rest:

- **Abandoned sessions.** Nothing in the API marks a session abandoned (no sweeper exists), so the filter tests seed those
  rows in the database (`support/db.ts`). They show that the filter and the page handle the status, not that a closed tab
  ever becomes one.
- **The realtime relay's hand-off.** The stack has no `OPENAI_API_KEY`, so the mock voice agent runs. `sdk-guards.spec.ts`
  asserts the relay's own refusals (a bad offer, one call per session, an unknown or ended session) over HTTP, but a call
  actually opened with a provider, its answer, and the hang-up at the deadline are `test_realtime_cap.py` only: the API
  reaches OpenAI by a fixed address that `PROVIDER_URLS` does not redirect, and an OpenAI key would also turn on
  the OpenAI summaries for the whole run.
- **Session limits, in part.** A project's hourly cap and its per-address cap are asserted (`sdk-guards.spec.ts`, the
  address supplied through `X-Forwarded-For` from the loopback peer). The organisation's and the platform's daily
  ceilings (200 and 500 a day) are not: no spec starts that many (`test_session_ceilings.py`).
- **Real Linear and GitHub.** `connections-oauth.spec.ts` and `connections-github-app.spec.ts` run the whole of our side of
  OAuth, the App setup redirect and the webhook against the fakes (`scripts/providers.ts`). What Linear's and GitHub's
  own sign-in and consent pages do, and whether their real token and API answers match the fakes, is not tested without
  real credentials; the fakes follow the documented request and response shapes only as far as Showbug uses them.
- **Production-only paths.** Local object storage instead of S3 (its signed `Content-Length`: `test_s3.py`), webhook
  address checks (off outside production), and the delivery worker, which runs inside the API here and as
  `python -m app.worker` in production.

Known bugs the suite notices but does not hide are marked with `test.fail` and say why in the test.

## Run it

```bash
bun install
bun run --filter e2e browsers      # once: Chromium, with its system libraries
bun run test:e2e                   # from the repository root, or: cd e2e && bun run test
```

That starts everything it needs, on its own ports and its own data, and removes none of yours:

- **MongoDB**: a throwaway single-node replica set in Docker (`mongo:8`, port 27115, `scripts/mongo.sh`). Its e2e
  databases are emptied at the start of every run. `bun run mongo:down` removes the container.
- **The API**: `scripts/api.sh`, `APP_ENV=development`, local object storage, the mock voice agent, the demo sign-in on.
  The environment is set in `playwright.config.ts` and blanks every key an `apps/api/.env` could supply.
- **The web app**: `bun run build && bun run start` in `apps/web`, a production build with the SDK, as it is served.
  Where Next already runs in `apps/web` (one process per directory), build a copy instead:
  `E2E_WEB_DIR=/path/to/copy/apps/web bun run test`.

Useful: `bunx playwright test tests/members.spec.ts`, `-g "invite"`, `--headed`, `--ui`, `bun run report`.
A failure leaves a trace and a screenshot in `test-results/`: `bunx playwright show-trace <trace.zip>`.

### Against a stack that is already up

```bash
BASE_URL=https://dev.showbugai.com API_URL=https://dev-api.showbugai.com \
E2E_DEMO_EMAIL=... E2E_DEMO_PASSWORD=... bun run test
```

With `BASE_URL` the suite starts nothing. A deployed environment keeps dev sign-in off, so it signs in with the demo
account, in one `qa-e2e` organisation, and everything it creates is named `qa-…`. Tests tagged `@local` are skipped:
they need a database to reach into, an API that can call back to this machine (webhooks, a customer's page), or a
fresh account per test. To run those against a stack you started yourself, add `E2E_LOCAL=1` and
`E2E_MONGODB_URI` (and `E2E_MONGODB_DB`, default `showbug_e2e`).

| Variable                                         | Default                    | Meaning                                                |
| ------------------------------------------------ | -------------------------- | ------------------------------------------------------ |
| `BASE_URL`, `API_URL`                            | the suite's own stack      | Run against these instead (both are required together) |
| `E2E_LOCAL`                                      | `1` for the suite's stack  | The stack is disposable: run the `@local` tests        |
| `E2E_MONGODB_URI`, `E2E_MONGODB_DB`              | the suite's Mongo          | Direct database access, for `@local` tests             |
| `E2E_DEMO_EMAIL`, `E2E_DEMO_PASSWORD`            | defined by the local stack | The demo sign-in account                               |
| `E2E_WEB_PORT`, `E2E_API_PORT`, `E2E_MONGO_PORT` | 3115, 8115, 27115          | Ports of the suite's own stack                         |
| `E2E_WEB_DIR`                                    | `apps/web`                 | Where to build and start the web app                   |
| `E2E_MONGO_CONTAINER`                            | `showbug-e2e-mongo`        | Name of the throwaway MongoDB container                |
| `E2E_LINEAR_PORT`, `E2E_GITHUB_PORT`             | 8116, 8117                 | The fake Linear and GitHub the API is pointed at       |

**Linear and GitHub** are fakes (`scripts/providers.ts`, started with the stack). The API reaches them through
`PROVIDER_URLS`, which it reads only outside production. All their state is kept per credential, so a test makes its
own with `provider("linear" | "github")` (`support/providers.ts`): `.credential`, `.revoked` (the provider refuses it),
`.issues()` and `.fail(status, times)`. The stack is also given a made-up Linear OAuth app and GitHub App
(`LINEAR_OAUTH_CLIENT_*`, `GITHUB_APP_*`, a key generated per run), so "Connect Linear" and "Install GitHub App" are
offered: the fakes answer the token endpoint (`.code`, `.expire()`, `.oauth()`) and the App's installation and token
endpoints (`.installCode(id)`, `.installation(id)`). The browser's trip to Linear's or GitHub's consent page is answered
by the test with `page.route`, as the provider would redirect back.

## Writing a test

- **Fixtures** (`support/fixtures.ts`). `owner` is a new account that owns a new organisation, with a browser already
  signed in (the session is made through the API, so only `auth.spec.ts` uses the sign-in form). `as(user)` opens a
  second signed-in browser, `hook` is a webhook endpoint, `site` a customer's page, `reporter` a visitor of it,
  `db` the stack's database.
- **Seed through the API** (`support/api.ts`): organisations, projects, members, and `record()`, which makes a
  session through the SDK routes the way the widget does. Only what no public route can do (a session's age,
  abandoning one) goes to the database (`support/db.ts`). Each test makes its own data, so tests run in parallel
  and need no cleanup on a disposable stack.
- **Hydration.** The pages are server-rendered, so a control is visible before React has attached to it, and a
  click, a typed value or a choice made in that window is lost. Use `act.click`, `act.fill` and `act.select`
  (`support/act.ts`) for the first touch of a server-rendered control. The widget is not React; use plain actions there.
- **Assert the outcome, not the click.** A flow is covered when the test checks what changed: the row in the API or
  the database, the fake provider's own issue list, the page that now shows the result, the status of the request. A
  test that only reaches a page or does not throw is not coverage; list what a spec cannot assert under _Not
  exercised_ instead.
- **Locators and waiting**: roles, labels and visible text; web-first assertions (`expect(...)`, `expect.poll`).
  No sleeps. To control timing, hold a request with `page.route` and release it from the test.
- Tag a test `@local` in its title when it needs a disposable stack.
