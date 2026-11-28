# Showbug web (`apps/web`)

Next.js 16 app (Cache Components) for showbugai.com: the waitlist landing page (`/`), the dashboard (`/dashboard`) and the demo host app that embeds the SDK (`/demo`). Read `AGENTS.md` and `node_modules/next/dist/docs/` before changing routing or caching.

```bash
bun run dev      # http://localhost:3000
```

## Waitlist

The form on `/` (`src/components/landing/waitlist-form.tsx`) posts straight to the API, `POST <API origin>/api/v1/waitlist`, which validates it, rate-limits by a salted IP hash and stores it in its own database. This app holds no database credentials. Email is the only required field; company, role, and workflow are optional design-partner qualification, and `website` is a honeypot. The browser also sends disclosed referral, campaign, locale, screen, viewport, and submission-timing telemetry; the API adds browser/device, language and the IP hash. Raw IP addresses are not stored.

The form reads only the status: `200` joined, `413` too long, `422` not an email, `429` too many attempts, anything else a generic retry message. How the route behaves, its database, its CORS origins and its limits are in `docs/deploy.md` ("Waitlist").

The API origin comes from `publicApiUrl()` (`PUBLIC_API_URL`, then `NEXT_PUBLIC_API_URL`) on the server, passed to the form as a prop. A production build fails without one, so a landing page never ships with a form that posts nowhere. On Vercel (showbugai.com) set `NEXT_PUBLIC_API_URL=https://api.showbugai.com`, and no Mongo variables.
