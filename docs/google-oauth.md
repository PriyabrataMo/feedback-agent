# Google sign-in setup

The dashboard signs people in with Google. You create one OAuth client per environment and set four
variables. Until you do, `/login` says Google sign-in is not configured; in development the page also
offers an email-only dev sign-in (the API refuses it when `APP_ENV=production`).

Steps in the Google Cloud console were written from memory of the console, not clicked through for this
project. Menu names change; the values to enter do not.

## 1. Create the OAuth client

1. Open <https://console.cloud.google.com/>, create or pick a project.
2. **APIs & Services → OAuth consent screen** (now "Google Auth Platform → Branding"). User type
   **External**. App name `Showbug`, your support email. Scopes: `openid`, `email`, `profile` (none of
   them needs Google's verification review). While the app is in "Testing", only the test users you
   list can sign in; publish it to let anyone in.
3. **Credentials → Create credentials → OAuth client ID**, type **Web application**.
4. **Authorised redirect URIs**, exactly:
   - local: `http://localhost:3000/api/auth/google/callback`
   - production: `https://<your-web-domain>/api/auth/google/callback`
5. Copy the client ID and the client secret.

Use a separate client for production so a leaked development secret cannot be used there.

## 2. Set the variables

Web (`apps/web/.env.local`, or Vercel environment variables):

| Name | Value |
|---|---|
| `GOOGLE_CLIENT_ID` | the client ID |
| `GOOGLE_CLIENT_SECRET` | the client secret. Server only; never prefix it with `NEXT_PUBLIC_` |
| `APP_URL` | the public origin of the web app, e.g. `https://showbugai.com`. It builds the redirect URI. Optional locally (the request's origin is used) |
| `SHOWBUG_API_URL` | where the Next server reaches the API. Optional; falls back to `NEXT_PUBLIC_API_URL`, then `http://localhost:8000` |

API (`apps/api/.env`, or Fly secrets):

| Name | Value |
|---|---|
| `GOOGLE_CLIENT_ID` | the **same** client ID. The API checks that each ID token was issued for it |
| `DASHBOARD_BASE_URL` | the web app's origin; used to build invite links |

The API needs no client secret: it only verifies tokens.

## 3. Check it

1. Start the stack (`bun run dev:all`), open `http://localhost:3000/login`, click **Continue with Google**.
2. You should land on `/onboarding` (first time) or `/dashboard`.

| Symptom | Cause |
|---|---|
| Google shows `redirect_uri_mismatch` | the URI in step 4 does not match `APP_URL` + `/api/auth/google/callback` character for character |
| Back on `/login` with "expired or opened in another browser" | the sign-in took over 10 minutes, or cookies are blocked |
| "Google did not complete the sign-in" | wrong client secret, or the code was used twice (reload) |
| "Your session has ended" straight after Google | the API's `GOOGLE_CLIENT_ID` differs from the web app's, or the API cannot reach `googleapis.com` |
| "Google has not verified that email address" | the Google account's address is unverified; use another account |

## How it works

`/api/auth/google/start` creates a `state`, a PKCE verifier and a `nonce`, stores them in a short-lived
httpOnly cookie (`sb_oauth`) and redirects to Google. `/api/auth/google/callback` checks `state`, exchanges the code
(with the verifier) for an ID token and posts `{id_token, nonce}` to the API's `POST /api/v1/auth/google`.
The API verifies the token against Google's published keys and answers with a dashboard token, which the
Next server stores in the `sb_session` cookie (httpOnly, SameSite=Lax, Secure in production, 7 days).

Over https (when `APP_URL` is an `https://` address) both cookies carry the `__Host-` prefix, `__Host-sb_session`
and `__Host-sb_oauth`, so a browser refuses them from a sibling subdomain or a plain-http page; the prefix needs
`Secure` and `Path=/`. Elsewhere (a dev server, a production build on localhost) the names stay plain. The server
still reads a plain `sb_session` for seven days after the rename, so the deploy signs nobody out
(`apps/web/src/lib/cookies.ts` says what to delete afterwards). An expired cookie must repeat the attributes
(`Secure`, `Path=/`) or the browser ignores it, which is why sign-out sets them again.
