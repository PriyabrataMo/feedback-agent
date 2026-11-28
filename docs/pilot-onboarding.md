# Pilot onboarding: one design partner

Operator checklist for bringing a partner onto prod. What the partner reads is the in-app docs at `/docs`;
send them `/docs/quick-start` and `/docs/privacy` before the call.

## 1. Before the call

Collect from the partner:

| Ask | Why |
|---|---|
| Every origin the widget runs on (scheme, host, port), staging and prod | Exact-match allow-list, no wildcards |
| Linear team, or an HTTPS webhook URL that verifies our signature | Tickets (section 4) |
| Which screens show data that must never be recorded | The video is a real copy of the tab: form fields are covered, other text on screen is not. Mark those areas `data-showbug-block`, or use `data-mask-all-text` (`/docs/privacy`) |
| Their Content-Security-Policy, if any | `/docs/install#csp` |
| The owner's work Google address | They sign in with it and accept the invite |

Check prod is ready: `https://<web>/docs` loads, `/sdk/loader.js` and `/sdk/session.js` answer with
`Access-Control-Allow-Origin: *`, and a test report on your own project reaches **Sessions**.

## 2. Organisation and people

1. Sign in to prod, create the partner's organisation (or let their owner create it on first sign-in).
2. **Members** → invite the owner's address as owner. Copy the link and send it; Showbug does not email
   invites. Links work for 7 days and only for the invited address.
3. They invite their own team (viewer, member, admin) from the same page.

## 3. Projects and keys

1. Create one project for production and one for staging and localhost, so tests use their own quota.
2. Add every origin. Changes apply within 30 seconds.
3. Leave the limits at their defaults (3 min, 30 per hour, 1,000 per 30 days) unless they ask.
4. Send the snippet from the project's **Install** section, or let them copy it after they join.

Rotation: create a new key, they deploy it, revoke the old one once its "last used" stops moving.
Emergency stop: **Pause project**, or revoke the key. Both take effect within 30 seconds.

## 4. Tickets

Today one tracker is configured per environment, in the API secret `showbug/<env>/api`:

- Linear: `LINEAR_API_KEY`, `LINEAR_TEAM_ID`, optional `LINEAR_LABEL_IDS` (comma-separated).
- Webhook: `TICKET_WEBHOOK_URL` (HTTPS), `TICKET_WEBHOOK_SECRET`. Share the secret with the partner over a
  secure channel; they verify `X-Feedback-Signature` as in `/docs/tickets#verify`.

Redeploy the API after changing it (`docs/deploy.md`). Every project in that environment uses this tracker, so
this only suits one partner per environment. Per-project connections are planned. With no tracker, tickets are
`skipped` and the partner works from the dashboard.

## 5. First report together

1. Partner pastes the snippet on staging, reloads, sees **Report a problem**.
2. They record a 30-second report on a page with a form; type into a field, click a failing button.
3. In **Sessions** check: video with both voices, page replay with the field masked, transcript, timeline with
   the click and any failed request, summary and steps. Ticket status is `created` (or `skipped`).
4. If anything fails, use `/docs/troubleshooting`.

## 6. Offboarding

- Pause the projects and revoke their keys.
- Recordings and replays in S3 expire after 30 days. Session records stay in the API's store and the tenant's
  MongoDB rows stay until deleted by an operator; there is no delete in the dashboard yet.

## 7. Known limits for a pilot

- Desktop Chrome (and likely other Chromium browsers) only; tab sharing required.
- Reports are limited per project (per hour, per month, and 10 an hour per visitor address, so a tester on one
  network may need that raised on the project page), and per organisation (200 in 24 hours): `/docs/limits`.
- The video covers form fields, editors, card numbers in page text and unreadable iframes; names, balances
  and other plain text on screen are recorded as shown unless marked (`/docs/privacy`). Audio is recorded as
  spoken. Keep the widget off screens whose plain text must never be recorded.
