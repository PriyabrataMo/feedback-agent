# Showbug web (`apps/web`)

Next.js 16 app (Cache Components) for showbugai.com: the waitlist landing page (`/`), the dashboard (`/dashboard`) and the demo host app that embeds the SDK (`/demo`). Read `AGENTS.md` and `node_modules/next/dist/docs/` before changing routing or caching.

```bash
bun run dev      # http://localhost:3000
```

## Waitlist

The form on `/` (`src/components/landing/waitlist-form.tsx`) posts straight to the API, `POST <API origin>/api/v1/waitlist`, which validates it, rate-limits by a salted IP hash and stores it in its own database. This app holds no database credentials. Email is the only required field; company, role, and workflow are optional design-partner qualification, and `website` is a honeypot. The browser also sends disclosed referral, campaign, locale, screen, viewport, and submission-timing telemetry; the API adds browser/device, language and the IP hash. Raw IP addresses are not stored.

The form reads only the status: `200` joined, `413` too long, `422` not an email, `429` too many attempts, anything else a generic retry message. How the route behaves, its database, its CORS origins and its limits are in `docs/deploy.md` ("Waitlist").

The API origin comes from `publicApiUrl()` (`PUBLIC_API_URL`, then `NEXT_PUBLIC_API_URL`) on the server, passed to the form as a prop. A production build fails without one, so a landing page never ships with a form that posts nowhere. On Vercel (showbugai.com) set `NEXT_PUBLIC_API_URL=https://api.showbugai.com`, and no Mongo variables.

## Dashboard data and the devtools

The dashboard reads through TanStack Query (`src/lib/query`). Each page starts its API calls on the server, all at once (`lib/server/prefetch.tsx`, `Hydrate`), and the browser keeps what came back, so the next visit to a page opens from the cache. The pages themselves are client views (`components/app/views`) that read the same queries (`useApi`).

- **Keys** all start with the organisation id (`["org", orgId, ...]`), so another organisation's data is never read from the cache. Signing out clears the cache; switching organisation drops the other one's.
- **Freshness** is set per query in `lib/query/queries.ts`: 5 minutes for who you are and the projects, 30 to 60 seconds for lists, 15 seconds for the delivery log. Lists also refetch when the tab regains focus.
- **Browser reads** go to `/api/bff/v1/...`, this site's own route, which adds the session token (the browser never holds it) and forwards only the reads listed in `READABLE`. Errors keep the API's `{error: {code, message}}` shape.
- **Changes** are server actions run through `lib/query/changes.ts`: each says which reads it makes stale, and a few show the result before the server answers (a role, a revoke, a pause) and put it back if refused. Add a new change there, not in a component.
- **Links** warm the data of their page on hover, focus and touch (`PrefetchLink`).

To see every query and its response, open the TanStack Query devtools (the flower button, bottom right):

- In development they are always on.
- In any other environment they are off, and add nothing to the bundle users download. Turn them on in that browser with `localStorage.showbugDevtools = "1"` and reload, or open any dashboard page once with `?devtools=1` (it is remembered; `?devtools=0` turns them off). The Mutations tab lists the changes that were made.
