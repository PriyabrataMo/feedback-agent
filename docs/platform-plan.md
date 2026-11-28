# Platform plan: sign-in, organisations, self-serve install

Written 2026-11-28. Goal (user): turn the prototype into an end-to-end product. Someone signs in with
Google, creates an organisation, creates a project, pastes one snippet into their site and sees reports
in a dashboard, with a guide good enough that they need no help from us.

Status words used below: **built** (code and tests exist), **partly** (works with a named limit),
**next** (planned, not started).

## 1. The product loop

1. Sign in with Google at `/login`.
2. First visit: `/onboarding` asks for an organisation name. The creator becomes its owner.
3. Create a project: a name and the origins the widget may run on. A public key is issued with it.
4. Copy the snippet from the project page into the site (`docs/integration.md`, public page `/docs`).
5. An end user clicks "Report a problem", records, ends. The session appears under Sessions.
6. Invite teammates by link; give them a role.

## 2. Architecture

```
Browser ──> Next.js (apps/web)  ──Bearer token──>  FastAPI (apps/api)  ──>  MongoDB
            · runs the Google OAuth code flow        · verifies Google's ID token
            · keeps the token in an httpOnly         · issues and checks dashboard tokens
              cookie (sb_session)                    · every org route checks membership + role
            · Server Components read, Server         · audit event on every write
              Actions write

Customer's site ──loader.js (data-key)──> FastAPI data plane (/api/v1/sessions…) ──> storage
```

Decisions and why:

- **The browser never holds the API token.** It lives in an httpOnly, SameSite=Lax cookie on the Next
  server, which forwards it as `Authorization: Bearer`. The API has no cookies, so it has no cross-site
  request forgery surface of its own. Replay events and video reach the browser through a small
  pass-through route on the Next server (`/api/bff/orgs/.../sessions/.../events|media`).
- **Google proves who you are; our database says what you may do.** The Next server runs the code flow
  with PKCE, `state` and a `nonce`. The API verifies the ID token itself (signature against Google's
  keys, issuer, audience, expiry, `email_verified`, nonce) and never trusts the Next server's word for
  the identity. Membership and role are rows in MongoDB, so removing a member takes effect on the next
  request.
- **Users are keyed by Google's `sub`**, not by email. An address can be reassigned; `sub` cannot.
- **Roles:** viewer < member < admin < owner. A non-member gets 404 (no organisation oracle); a member
  with too low a role gets 403. An organisation always keeps at least one owner (checked in a
  transaction).
- **Public keys are safe to publish.** A key only works from the project's allowed origins and inside
  the project's limits.
- **Limits are per project** and can only move inside platform ceilings (`app/tenancy/limits.py`).

## 3. What is built

| Area | Status | Where |
|---|---|---|
| Google sign-in, sign-out, dev sign-in (non-production only) | built | `apps/api/app/tenancy/google.py`, `accounts.py`; `apps/web/src/app/api/auth/google/*`, `lib/server/google.ts` |
| Organisations: create, rename, list mine | built | `app/tenancy/orgs.py`, `routes/dashboard.py` |
| Members: list, change role, remove, leave | built | same |
| Invites: create, list, revoke, preview, accept (email must match) | built, link is copied by hand | same |
| Projects: create, edit origins and limits, pause | built | `app/tenancy/projects.py` |
| Keys: issue, list, revoke | built | `app/tenancy/sdk_keys.py` |
| Sessions list, detail, replay, video for an organisation | partly (see 4) | `routes/org_sessions.py` |
| Audit log | built | `app/tenancy/audit.py` |
| Dashboard UI for all of the above | built | `apps/web/src/app/dashboard`, `components/app` |
| Public install guide | built | `/docs`, `docs/integration.md` |
| React component | built, not published | `packages/react` |

## 4. Known limits (do these before real customers)

1. **Session rows are still in SQLite** (`app/sessions.py`). Organisation projects work through a bridge:
   the data plane resolves the key in MongoDB, then stores the session row locally. One API machine
   only; move sessions to MongoDB (the collections and guards in `docs/tenancy.md` are designed for it).
2. **Tickets are skipped for organisation projects.** The worker marks them `skipped`; the per-project
   sink (Linear or webhook) has storage (`secretbox.py`) but no dashboard screen or route yet.
3. **Invites are emailed through SES** (`docs/deploy.md`, "Email"), with the link still shown as a fallback. SES needs DKIM verified and, outside the sandbox, production access.
4. **Key revocation takes up to 30 seconds** to reach the data plane (key cache).
5. **No delete** for organisations, projects or sessions from the dashboard, and no retention sweep.
6. **No billing or plans.** Limits are the only usage control.
7. **`@showbug/react` is not on npm.** The guide gives a copy-paste component instead.
8. **Google sign-in was not exercised against real Google in development**: it needs an OAuth client
   (`docs/google-oauth.md`). The verifier is covered by tests with locally signed tokens.
9. Storage findings from `docs/storage-plan.md` (S3 upload content type, in-memory stitching) still hold.

## 5. Next, in order

1. Sessions into MongoDB; remove the SQLite bridge and the dev-only `/api/v1/admin` routes.
2. Ticket sink per project (dashboard screen, sealed secret, worker reads it), then the review queue.
3. Delete and retention (session, project, organisation) using the purge design in `docs/storage-plan.md`.
4. Invite and notification email.
5. Publish `@showbug/react`; version the hosted loader (`/sdk/v1/loader.js`).
6. Billing and plan limits.
7. Enterprise sign-in (SAML or OIDC per organisation) if a customer needs it.

## 6. Decisions this reverses

- **Auth0 (2026-10-25) is replaced by Google sign-in.** The user asked for Google OAuth directly. It
  removes a vendor, its free-plan limits and three tenants to run; the split stays the same (an
  identity provider says who, our database says what). `docs/auth0-plan.md` is kept for the record and
  marked superseded. The custom password code (`passwords.py`) is unused.
- **"No public signup" is replaced by self-serve.** Anyone with a Google account can create an
  organisation. Abuse is bounded by a cap of 20 organisations per user and by per-project limits. The landing
  page still says access is by pilot request; that copy has not been changed.
