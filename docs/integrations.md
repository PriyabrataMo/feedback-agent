# Integrations: Linear, GitHub Issues, webhooks

There are two levels.

- A **connection** belongs to the organisation: one Linear workspace or one GitHub account or installation, connected
  once. It holds the sealed credentials (an OAuth grant, a GitHub App installation, an API key or a token).
  Owners and admins manage connections at `/dashboard/<org>/settings/integrations`; everyone in the organisation can see them.
- A **destination** belongs to a project. A Linear or GitHub destination refers to a connection and chooses only the
  team or the repository, and the labels. A webhook destination holds its own URL, events and signing secret:
  webhooks stay on the project. A project can have up to 10 destinations. Admins and owners manage them at
  `/dashboard/<org>/projects/<project>/integrations`, where adding one means **picking a connection the organisation
  already has, or connecting a new one right there**.

When a session ends, every active (or paused) destination gets one **delivery**:

- Linear and GitHub destinations get an issue, created with their connection's credentials.
- Webhooks get the events they subscribe to.

**Disconnecting** a connection removes it, and every project's destination that sends through it, and cancels what
those had queued. Linear is told to revoke an OAuth grant; an API key or a token is only forgotten here, so revoke it
at the provider too. Issues already created stay where they are. Removing one project's destination does not touch the
connection.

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
  - Backoff is full jitter between 30s and `min(6h, 30s·2^(n-1))`, for up to 12 attempts. `Retry-After` is honoured,
    even on a refusal.
  - A timeout, a network error, 408, 425, 429 or a 5xx is retried.
  - Any other 4xx, or a redirect, is permanent: it is dead after 3 attempts.
  - Dead rows show as **Failed** in the delivery log and can be retried by hand.
  - The session page's "Retry ticket" retries every dead delivery of that session. "Send to connected trackers"
    does the same and also sends the session to each active or paused destination that never got it, which is how
    a report that ended before anything was connected is sent afterwards. It queues each destination once, however
    often it is pressed.
- **Idempotency.**
  - Each delivery has a unique key: `destination:session:event`, plus the source tracker for `ticket.created`.
  - **Linear:** the issue id is a UUID derived from that key. A retry after a lost response finds the existing issue instead of creating a second one.
  - **GitHub:** the issue body carries `<!-- showbug-delivery:<id> -->`. Before creating again, the worker looks for that marker among recent issues.
  - **Webhooks:** `Showbug-Event-Id` and the payload `id` are stable across retries. Receivers should de-duplicate on it.
- **Fairness and protection.**
  - Each destination has a per-minute rate limit: Linear 60, GitHub 30, webhook 120.
  - It also has a circuit breaker. After 5 consecutive failures it backs off from 1 minute, doubling, up to 1 hour, and its queued deliveries wait.
  - A destination that is paused, rate-limited or open-circuit defers its rows without spending an attempt. Other projects keep flowing.
  - A **paused** destination holds reports rather than dropping them: sessions that end while it is paused still get a
    delivery, which waits and is sent when the destination is resumed.
  - A connection whose credentials the provider refuses (a revoked key, an uninstalled App) is marked `error`.
    Everything sending through it fails at once, visibly, without trying again, and its destinations read
    **Reconnect**. Testing it (which passes once it is fixed) makes it `active` again; then retry what failed.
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

Every field is `snake_case`, and every `created_at` is UTC ISO-8601 with milliseconds and a `Z`.

| Event | Sent when | `data` |
|---|---|---|
| `session.completed` | a session ends | `session_id`, `project_id`, `org_id`, `session` (`url`, `started_at`, `ended_at`, `recording_url`), `report` (`title`, `summary`, `repro_steps`, `expected`, `actual`, `severity`, `area`…) |
| `ticket.created` | a Linear or GitHub issue was created for the session | `session_id`, `project_id`, `org_id`, `ticket` (`provider`, `external_id`, `url`) |

`ticket.created` is sent once for each tracker that made an issue, so a project with both Linear and GitHub sends two
for a session. The admin can also send a test event, of type `ping`, with `data.destination_id` and `data.message`.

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

There are two ways to connect the workspace. Connecting the same workspace through OAuth again renews its connection
in place, so its destinations carry on.

- **Connect Linear** uses OAuth 2.0 with `actor=app`. Issues are created by the "Showbug" app, not a person. It uses PKCE and a single-use state bound to the user who started the flow. Tokens are refreshed automatically, by whichever delivery finds one expired first.
- **Use an API key** takes a personal key pasted by an admin. Issues are created as the key's owner.

Then, on a project, a destination picks the team, plus optional labels and a Linear project. Identifiers such as
`cart.total` are put in backticks in the issue, because Linear turns any `word.word` into a link.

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

Then, on a project, a destination picks the repository and labels.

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

If an App is uninstalled or suspended, its connection reads **Needs reconnecting** and so do the destinations that send
through it. Unsuspending brings them back. The repository list is everything the App or the token can see.

## Secrets

- Every token, refresh token and signing secret is encrypted with `SECRETS_KEY` (Fernet). A connection's are bound to its organisation and the connection; a webhook's signing secret to its project and destination.
- They are declared as data-layer secret fields, so no read returns them unless it names them. Only the delivery worker and the connection checks do.
- The dashboard sees only "connected as …". A webhook secret is shown once, at creation or rotation.
- Every change is in the audit log: `connection.created`, `.renewed`, `.tested` and `.removed`; `integration.connected`, `.updated`, `.secret_rotated`, `.tested` and `.removed`; and `delivery.retried`.

## Moving off the environment-wide tracker

`LINEAR_API_KEY`/`LINEAR_TEAM_ID` and `TICKET_WEBHOOK_URL`/`TICKET_WEBHOOK_SECRET` no longer apply to dashboard projects. Only the built-in local dev project still reads them.

To carry an existing setup over to a project, run this with those variables set. A Linear key becomes a connection of
the organisation and a destination of the project that sends through it:

```
python -m app.cli import-env-destination <org_id> <project_id>
```

Then clear those keys from the secret.

## Moving to connections (expand, then contract)

Before connections, each Linear or GitHub destination held its own credentials. Migration `0007_connections` is the
**expand** half, and the build that is still running keeps working while it runs, because it only adds: the
`connections` collection, an optional `connection_id` on destinations, and `project_id` no longer required on OAuth
states (they can start from an organisation's settings). Its backfill gives **each existing Linear and GitHub
destination a connection**, with its credentials re-sealed to the connection; one organisation's destinations with
the same API key, token or App installation share one (an OAuth grant is never shared). A destination whose secret
cannot be opened is left as it was, to be connected again, and counted. A destination that was in `error` becomes
`active` and its connection `error`. The deploy log shows one line: how many destinations were adopted into how many
connections, and how many were skipped.

The backfill needs the API's `SECRETS_KEY` (and `SECRETS_KEY_PREVIOUS`). Without a key in production, with a key that
is malformed, or with one that opens none of the destinations' secrets (and no existing connection either), the
migration fails and is **not** recorded as applied, so the deploy stops before the API container is replaced. Fix the
env file and deploy again; the migration's lease lets another run take over after 2 minutes. Before the first run on a
database with tracker destinations, count them (`destinations` with `kind` `linear` or `github`) to compare with the
log line.

Run the backfill again by hand, with the API's env file, at any time (it changes nothing it already did):

```
python -m app.cli adopt-connections
```

The destinations keep their own sealed credentials until the **contract** half, a later migration, once no build
reads them: run the backfill once more to catch a destination the old build made meanwhile, then remove `secret_enc`,
`refresh_enc` and `token_expires_at` from Linear and GitHub destinations and require `connection_id` on them. A
rollback to the previous build is safe only briefly: see "Roll back prod" in [releasing.md](releasing.md).
