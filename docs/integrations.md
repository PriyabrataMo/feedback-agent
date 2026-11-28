# Integrations: Linear, GitHub Issues, webhooks

Each project can connect up to 10 **destinations**. When a session ends, every active destination gets one
**delivery**:

- Linear and GitHub destinations get an issue.
- Webhooks get the events they subscribe to.

Admins and owners manage destinations at `/dashboard/<org>/projects/<project>/integrations`. Viewers can see them and the delivery log.

## How delivery works

- **Outbox.** A session's `ended` state and its `deliveries` rows are written in one MongoDB transaction
  (`app/tenancy/recordings.py`). If the session ended, its deliveries exist. If the write failed, neither does.
- **Queue.** The `deliveries` collection is the queue. A worker claims a row with one `findOneAndUpdate`:
  - It takes either a pending row that is due, or a running row whose lease expired.
  - It sets `status=running`, a 5-minute `lease_until` and `lease_owner`, and `attempts += 1`.
  - Indexes `claim` and `lease` back that query.
  - If a worker crashes, its lease runs out and another worker takes the row.
  - Every outcome write checks `lease_owner`, so a late worker cannot overwrite a newer outcome.
- **Retries.**
  - Backoff is full jitter between 30s and `min(6h, 30s·2^(n-1))`, for up to 12 attempts. `Retry-After` is honoured.
  - A timeout, a network error, 408, 425, 429 or a 5xx is retried.
  - Any other 4xx, or a redirect, is permanent: it is dead after 3 attempts.
  - Dead rows show as **Failed** in the delivery log and can be retried by hand.
  - The session page's "Retry ticket" retries every dead delivery of that session.
- **Idempotency.**
  - Each delivery has a unique key: `destination:session:event`, plus the source tracker for `ticket.created`.
  - **Linear:** the issue id is a UUID derived from that key. A retry after a lost response finds the existing issue instead of creating a second one.
  - **GitHub:** the issue body carries `<!-- showbug-delivery:<id> -->`. Before creating again, the worker looks for that marker among recent issues.
  - **Webhooks:** `Showbug-Event-Id` and the payload `id` are stable across retries. Receivers should de-duplicate on it.
- **Fairness and protection.**
  - Each destination has a per-minute rate limit: Linear 60, GitHub 30, webhook 120.
  - It also has a circuit breaker. After 5 consecutive failures it backs off from 1 minute, doubling, up to 1 hour, and its queued deliveries wait.
  - A destination that is paused, rate-limited or open-circuit defers its rows without spending an attempt. Other projects keep flowing.
- **Workers.**
  - Run `python -m app.worker`, which runs `WORKER_CONCURRENCY` jobs at a time (default 8). Run as many processes as you like.
  - SIGTERM stops claiming new jobs, waits 20s for running ones, then hands back the leases of jobs that have not finished.
  - In development the API runs a worker in-process unless `DELIVERY_WORKER=off`. Production never does.
- **Observability.**
  - Logs are one JSON line per delivery outcome on `showbug.deliveries`.
  - `/readyz` reports `deliveries.due`, `oldestDueSeconds` and `dead`.
  - Succeeded rows are deleted after 30 days.

## Webhooks

The payload, schema v1:

```json
{"id":"evt_…","type":"session.completed","created_at":"2026-11-28T10:00:00.000Z","data":{…}}
```

| Event | Sent when | `data` |
|---|---|---|
| `session.completed` | a session ends | `session` (url, times, recording_url), `report` (title, summary, steps, severity…) |
| `ticket.created` | a Linear or GitHub issue was created for the session | `ticket` (`provider`, `externalId`, `url`) |

The admin can also send a test event, of type `ping`.

Headers:

```
Showbug-Event-Id: evt_…
Showbug-Signature: t=1764324000,v1=<hex hmac-sha256(secret, "<t>.<raw body>")>
```

To verify a delivery, follow these steps:

1. Compute the HMAC over `t + "." + raw body` with your `whsec_…` secret.
2. Compare it in constant time with any `v1=` value in the header.
3. Reject the delivery if `t` is more than 5 minutes old.
4. Answer with a 2xx within 10 seconds.

After **Rotate secret**, both secrets sign each delivery (two `v1=` values) for 24 hours.

Limits:

- The URL must be https in production.
- The host must resolve only to public addresses. Private, loopback and link-local addresses are refused, and so is cloud metadata.
- Redirects are not followed.
- Response bodies are capped at 64 KB.

## Linear

There are two ways to connect.

- **Connect Linear** uses OAuth 2.0 with `actor=app`. Issues are created by the "Showbug" app, not a person. It uses PKCE and a single-use state bound to the user who started the flow. Tokens are refreshed automatically.
- **Use an API key** takes a personal key pasted by an admin.

Then pick a team, plus optional labels and a Linear project.

To set up OAuth, do this once per environment:

1. Go to Linear → Settings → API → OAuth applications → **New**.
2. Set the name to `Showbug` (`Showbug dev` / `Showbug preprod` for the test environments).
3. Set the callback URL:

| Env | Callback URL |
|---|---|
| prod | `https://app.showbugai.com/integrations/callback/linear` |
| preprod | `https://preprod.showbugai.com/integrations/callback/linear` |
| dev | `https://dev.showbugai.com/integrations/callback/linear` |
| local | `http://localhost:3000/integrations/callback/linear` |

4. Put the client id and secret in `showbug/<env>/api` as `LINEAR_OAUTH_CLIENT_ID` and `LINEAR_OAUTH_CLIENT_SECRET`.

Scopes requested: `read,issues:create`.

## GitHub Issues

There are two ways to connect.

- **Install GitHub App** uses an installation and short-lived installation tokens, scoped to the chosen repository. When the browser comes back, the API checks the installation belongs to the signing-in GitHub user.
- **Use a token** takes a fine-grained PAT with **Issues: Read and write** on the repository.

Then pick a repository and labels.

To set up the App, do this once per environment:

1. Go to GitHub → Settings → Developer settings → GitHub Apps → **New GitHub App**.
2. Set **Callback URL** and **Setup URL** to the same address, and turn on **Request user authorization (OAuth) during installation**. Turn on **Redirect on update** too.

| Env | Callback / Setup URL | Webhook URL |
|---|---|---|
| prod | `https://app.showbugai.com/integrations/callback/github` | `https://api.showbugai.com/api/v1/integrations/github/webhook` |
| preprod | `https://preprod.showbugai.com/integrations/callback/github` | `https://preprod-api.showbugai.com/api/v1/integrations/github/webhook` |
| dev | `https://dev.showbugai.com/integrations/callback/github` | `https://dev-api.showbugai.com/api/v1/integrations/github/webhook` |

3. Turn the webhook on, with a random secret: `openssl rand -hex 32`.
4. Under **Subscribe to events**, nothing extra is needed: installation events are always sent.
5. Set repository permissions: **Issues: Read and write**, and **Metadata: Read-only**.
6. Generate a private key (a `.pem` file).
7. Put these in `showbug/<env>/api`:
   - `GITHUB_APP_ID`
   - `GITHUB_APP_SLUG` (the name in the App's URL)
   - `GITHUB_APP_PRIVATE_KEY` (the PEM; literal `\n` is accepted)
   - `GITHUB_APP_CLIENT_ID`
   - `GITHUB_APP_CLIENT_SECRET`
   - `GITHUB_APP_WEBHOOK_SECRET`

If an App is uninstalled or suspended, its destinations show **Reconnect**. Unsuspending brings them back.

## Secrets

- Every token, refresh token and signing secret is encrypted with `SECRETS_KEY` (Fernet). Each one is bound to its org, project, destination and purpose.
- They are declared as data-layer secret fields, so no read returns them unless it names them.
- The dashboard sees only "connected as …". A webhook secret is shown once, at creation or rotation.
- Every change is in the audit log: `integration.connected`, `.updated`, `.secret_rotated`, `.tested` and `.removed`, plus `delivery.retried`.

## Moving off the environment-wide tracker

`LINEAR_API_KEY`/`LINEAR_TEAM_ID` and `TICKET_WEBHOOK_URL`/`TICKET_WEBHOOK_SECRET` no longer apply to dashboard projects. Only the built-in local dev project still reads them.

To carry an existing setup over to a project, run this with those variables set:

```
python -m app.cli import-env-destination <org_id> <project_id>
```

Then clear those keys from the secret.
