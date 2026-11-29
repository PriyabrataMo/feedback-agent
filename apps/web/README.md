# Showbug web (`apps/web`)

Next.js 16 app (Cache Components) for showbugai.com: the waitlist landing page (`/`), the dashboard (`/dashboard`) and the demo host app that embeds the SDK (`/demo`). Read `AGENTS.md` and `node_modules/next/dist/docs/` before changing routing or caching.

```bash
bun run dev      # http://localhost:3000
```

## Waitlist

`/` posts to the same-origin route handler `src/app/api/waitlist/route.ts`. Email is the only required field; company, role, and workflow are optional design-partner qualification, and `website` is a honeypot. The browser also sends disclosed referral, campaign, locale, screen, viewport, and submission-timing telemetry. The route enriches this with browser/device, language, coarse Vercel location, and a salted IP hash, then stores the result in the MongoDB `client` and `request` objects. Raw IP addresses are not stored.

The route uses Zod as its runtime and TypeScript schema, applies a MongoDB-backed rate limit, and upserts by normalized email. A later email-only submission updates telemetry without erasing qualification details supplied earlier. It retains real error states: `200 {ok:true}`, `413 request_too_large`, `422 invalid_request`, `429 rate_limited`, `502 unavailable`.

Configure `MONGODB_URI` and a long random `WAITLIST_IP_SALT` in the web deployment. `MONGODB_DB` defaults to `showbug`. `PUBLIC_API_URL` (the API as browsers reach it) and `SITE_URL` (this site's origin) are read at run time, so one build serves every environment; see `.env.example`.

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
