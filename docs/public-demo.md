# Public demo (showbugai.com/demo)

A no-signup demo: a visitor breaks something in **Northwind Billing**, a sample app with planted bugs, reports it
out loud with the real widget, and reads the report it made. The summary, steps, console errors, failed requests
and transcript also become a public GitHub issue in a demo repository.

What is built where:

| Part | Where |
| --- | --- |
| Sample app, consent gate, payoff page, busy state | `apps/web/src/app/demo/` |
| "Try the live demo" links (landing hero, docs header) | `apps/web/src/components/landing/demo-cta.tsx` |
| On/off rule for the page and the links | `apps/web/src/lib/demo-enabled.ts` |
| Loader events (`data-demo`) and Turnstile token (`data-challenge`) | `packages/sdk/src/loader.ts` |
| Demo limits, view token, Turnstile check | `apps/api/app/routes/sdk.py`, `apps/api/app/tenancy/demo.py` |
| The visitor's view of their report | `POST /api/v1/demo/sessions/{id}` (`apps/api/app/routes/demo.py`) |
| Public issue body and moderation | `apps/api/app/integrations/public_demo.py` |
| Hourly retention | `apps/api/app/tenancy/lifecycle.py` (`queue_hourly_expiry`) |
| Setup command | `python -m app.cli demo-setup` |

## How it behaves

- **Public demo mode is a project setting** (`public_demo` on the project row), off for every project. Only
  `demo-setup` turns it on; there is no dashboard or API control for it, so a customer project can never be
  switched into it.
- **Consent first.** The widget's script is added to the page only after the visitor ticks the consent box (and,
  when Turnstile is configured, passes its check). The box says: this tab only; the summary and transcript become
  a public GitHub issue; say nothing personal; the recording is deleted within a day. Customer pages are
  unchanged: the loader sends events only with `data-demo` on its script tag.
- **Desktop Chrome only.** Other browsers are told so and can still look at the sample app.
- **The visitor sees their own report only.** Starting a demo session returns a random view token, kept
  hashed on the session. `POST /api/v1/demo/sessions/{id}` with the demo key and that token returns a redacted
  view: summary, expected/actual, steps, transcript, console errors, failed requests, browser name, issue status
  and link. A wrong token, another project's session or a customer key all get 404. No video, replay, user
  agent, address, user or page text is returned.
- **No recording is published.** The payoff page says the team would also get the recording and replay; they
  are not shown. (Showing video publicly is an open question for the owner.)
- **The public issue** has the summary, expected vs actual, steps, browser name, page, console errors, failed
  requests and transcript, and nothing else: no recording or replay links, no session id, no user agent, no
  address, no identified user.
- **Moderation before filing.** The issue text goes through OpenAI's moderation endpoint
  (`omni-moderation-latest`) first. A flagged report is not filed (the delivery is skipped with reason
  `moderation`); the visitor still sees the report and is told it was not filed. A moderation outage is retried
  like any delivery failure. In production without `OPENAI_API_KEY` nothing is filed.

## Limits (server side, demo project only)

| Limit | Value | Setting |
| --- | --- | --- |
| Demo sessions per day | 50 | `DEMO_DAILY_SESSIONS` (API) |
| Sessions per visitor address | 2 per hour, 5 per day | fixed (`app/tenancy/limits.py`) |
| Report length | 90 seconds | fixed |
| Demo project, per hour / month | 30 / 1000 | stored by `demo-setup` |
| Bot check | Cloudflare Turnstile, when both keys are set | `TURNSTILE_SITE_KEY` (web), `TURNSTILE_SECRET_KEY` (API) |

Demo sessions do **not** count toward `PLATFORM_DAILY_SESSIONS` or `ORG_DAILY_SESSIONS`, and those caps do not
stop the demo: it has its own ceiling. When the daily cap is reached the API answers `503 demo_busy` and the page
shows "The demo is busy" with a link to the video at `DEMO_VIDEO_URL`. Addresses are kept only as salted hashes
(`WAITLIST_IP_SALT`, as for the other per-address limits). Turnstile is skipped when its keys are unset; with a
secret set, a missing or failed token is refused (`403 challenge_failed`), and a Turnstile outage refuses too.

## Retention

`demo-setup` stores `retention_hours` (default 24, at most 240) on the demo organisation. The lifecycle scheduler
queues an expire job for such an organisation **every hour** (instead of daily), and it deletes the demo's
sessions and their media older than that many hours, the same way the normal retention expiry does. The GitHub
issues stay: they are public by design.

There is no separate sweeper. With `LIFECYCLE=off` on the API, the hourly expiry stops with the rest of the
lifecycle jobs, and **nothing is deleted** until it is turned back on. Keep `LIFECYCLE` on wherever the demo runs.

## Set it up in an environment

Do these per environment (dev, then prod). Nothing here writes to the database by hand.

1. **Make the org, project and key.** On the API host, in `apps/api` with that environment's API settings (as
   for `python -m app.cli migrate`):

   ```sh
   python -m app.cli demo-setup <owner email> https://showbugai.com 24
   ```

   The owner is a real account that will manage the demo (sign in with it once afterwards). The origin is the
   site that serves `/demo` (the dev site's origin in dev). It prints `DEMO_ORG_ID`, `DEMO_PROJECT_ID` and
   `DEMO_PUBLIC_KEY`. Running it again makes a second org: run it once per environment.
2. **Connect the public repository.** Create a public repository for demo issues. Sign in to the dashboard as
   the owner, open the "Showbug demo" organisation, project "Northwind Billing", Integrations, and add a GitHub
   destination for that repository (GitHub App or a fine-grained token with Issues: read and write on that repo
   only). Public demo mode applies to it automatically because the project is a demo project.
3. **API settings** (`showbug/<env>/api`): `OPENAI_API_KEY` must be set (moderation; summaries).
   `LIFECYCLE` must not be `off`. Optional: `DEMO_DAILY_SESSIONS` (default 50), `TURNSTILE_SECRET_KEY`.
   Restart the API after changing them.
4. **Web settings** (Vercel, for the site that serves `/demo`): `DEMO_PUBLIC_KEY` (the key printed in step 1),
   `PUBLIC_API_URL` (already set where the dashboard works). Optional: `TURNSTILE_SITE_KEY`, `DEMO_VIDEO_URL`
   (the 40-second video shown when the demo is busy), `DEMO_REPO_URL` (linked when filing is slow),
   `DEMO_SITE_URL` (the standalone demo site; the "Try the live demo" links go there when set). Redeploy:
   Vercel applies env changes on the next deployment.
5. **Check:** open `/demo` in desktop Chrome, make a report, see the payoff page and the issue.

## The demo site (demo.showbugai.com)

The public demo also runs as its own site, a catalog of sample apps (Northwind Billing, Brightcart, Pulse) in the
public repository `PriyabrataMo/showbug-demo`, deployed on Vercel. It embeds the widget the way any customer site
does, from another origin, so it needs nothing new from the API:

- The loader comes from `https://app.showbugai.com/sdk/loader.js` with `data-key`, `data-api="https://api.showbugai.com"`
  and `data-demo`. `/sdk/*` is served with `Access-Control-Allow-Origin: *`, which the cross-origin `import()` of
  `session.js` needs.
- The API answers CORS (the preflight and every demo call) for an origin the demo project allows, and only for
  it. Run `demo-setup` with the site's origin: `python -m app.cli demo-setup <owner email> https://demo.showbugai.com 24`.
  All the sample apps share that one project and key; the issue's "Page" line tells them apart.
- Turnstile: add `demo.showbugai.com` to the widget's hostnames in Cloudflare. The site key goes to the demo site
  (`NEXT_PUBLIC_TURNSTILE_SITE_KEY`), the secret stays on the API (`TURNSTILE_SECRET_KEY`).
- Connect the GitHub destination (step 2 above) to `PriyabrataMo/showbug-demo`, so reports land in that repository's
  issues.
- On the main site set `DEMO_SITE_URL=https://demo.showbugai.com`: the "Try the live demo" links go there instead of
  `/demo`, whether or not the in-app `/demo` is on.

The site's own README lists its env vars (`NEXT_PUBLIC_SHOWBUG_KEY`, `NEXT_PUBLIC_SHOWBUG_API`,
`NEXT_PUBLIC_SHOWBUG_LOADER`, ...).

## Turn it off

- **One step:** remove `DEMO_PUBLIC_KEY` from the web settings and redeploy. `/demo` answers 404 and the "Try
  the live demo" links disappear.
- **Immediately, without a deploy:** revoke the demo key in the dashboard (project Northwind Billing, Keys). The
  page stays up but every new report is refused.
- **Pause:** set `DEMO_DAILY_SESSIONS=0` on the API and restart it. The page shows the busy state and the video.

## Cost at the caps

A report costs about **$0.13** (realtime voice for up to 90 seconds plus the summary; moderation is free). The
daily cap bounds it: **50 × $0.13 ≈ $6.50 per day**, about $200 per 30-day month if the demo is full every day.
Raising `DEMO_DAILY_SESSIONS` raises this linearly. Storage is negligible: media is deleted within a day.
