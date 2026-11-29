# End-to-end tests

Playwright (Chromium) drives the real dashboard, the real widget and the real API, so the golden flows keep working.
Every pull request runs them (`.github/workflows/e2e.yml`).

| Spec                       | What it covers                                                                                                                                                                                                                    |
| -------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `auth.spec.ts`             | Demo sign-in and sign-out, a wrong password, the redirect from a private page, the organisation switcher                                                                                                                          |
| `projects.spec.ts`         | Create a project, the snippet and its copy button, edit allowed origins, create and revoke a key                                                                                                                                  |
| `members.spec.ts`          | Invite (the status moves to Sent, then Accepted), change a role, remove, resend and revoke an invite, role limits                                                                                                                 |
| `sessions-filters.spec.ts` | The Sessions list: every filter, search, sort, Clear, Back and Forward, links with filters, and a regression test for a filter that waits on the API. Abandoned sessions are written straight into the database (`support/db.ts`) |
| `sessions-scale.spec.ts`   | The list at scale: 50 at a time, Load more and the total, oldest first, search and filters past the loaded rows, search keeping the filters                                                                                       |
| `hydration.spec.ts`        | Forms and choices rendered on the server stay disabled until the page is interactive: sign-in, settings, the landing form                                                                                                         |
| `session-detail.spec.ts`   | Replay, transcript click-to-seek, the console and network tabs, the ticket panel, empty states, another organisation's session                                                                                                    |
| `integrations.spec.ts`     | Add a webhook, a signed test event, deliveries in the log, a failed delivery and its Retry, pause and remove                                                                                                                      |
| `connections.spec.ts`      | Linear and GitHub connected once per organisation, destinations per project, test, deliver, retry, a missed session, disconnect, a pause holds                                                                                    |
| `settings.spec.ts`         | The audit log, rename, the last owner cannot leave, API tokens (shown once, work, revoke)                                                                                                                                         |
| `docs.spec.ts`             | Every page of the docs navigation loads, and the logo goes to the dashboard                                                                                                                                                       |
| `ux.spec.ts`               | Theme on a first visit, ways in, the last organisation, breadcrumbs, search, titles and summaries, the player layout, dense rows and phone cards, more                                                                            |
| `a11y.spec.ts`             | axe (WCAG 2.2 AA, light and dark) on the main pages, failing on anything serious or critical; focus after a failed form, in dialogs, on cards; names that match what is shown, the sessions count read out                        |
| `widget.spec.ts`           | The widget on a customer's page: record, upload, end, and the session appears in the dashboard with its replay, video, transcript and masked card number                                                                          |
| `waitlist.spec.ts`         | Nothing yet: both tests are `test.skip` until `feat/waitlist-api` is merged                                                                                                                                                       |

### Not exercised end to end

These have API tests (`apps/api/tests`) but no browser test, so a pass here says nothing about them:

- **Abandoned sessions.** Nothing marks a session abandoned yet, so the filter tests seed those rows in the database.
- **The realtime relay.** The stack has no `OPENAI_API_KEY`, so the mock voice agent runs and `POST /sessions/{id}/realtime`,
  the one-call cap and the hang-up are never reached (`test_realtime_cap.py`).
- **Session limits.** `APP_ENV=development` and a loopback client skip the per-address limit, and no spec starts enough
  sessions to reach any ceiling (`test_session_ceilings.py`).
- **Deleting a session.** No spec deletes one (`test_session_delete.py`).
- **Linear OAuth and the GitHub App.** `connections.spec.ts` connects with a Linear API key and a GitHub token only: OAuth
  start and completion, token refresh, the App install callback and the GitHub webhook are API-tested only
  (`test_connections.py`).
- **Production-only paths.** Local object storage instead of S3 (its signed `Content-Length`: `test_s3.py`), webhook
  address checks (off outside production), and the delivery worker, which runs inside the API here and as
  `python -m app.worker` in production.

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
`.issues()` and `.fail(status, times)`.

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
- **Locators and waiting**: roles, labels and visible text; web-first assertions (`expect(...)`, `expect.poll`).
  No sleeps. To control timing, hold a request with `page.route` and release it from the test.
- Tag a test `@local` in its title when it needs a disposable stack.
