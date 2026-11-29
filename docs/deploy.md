# Deploying Showbug: local setup and the AWS box

Rewritten 2026-11-28. Everything in "AWS" was run that day. The Fly.io, Atlas and Vercel runbook that was here is gone: the app runs on one EC2 machine.

## Local

```sh
bun run setup        # tools, dependencies, env files, MongoDB, SDK bundle
bun run dev:all      # MongoDB replica set, API on :8000, web on :3000
bun run test:api     # needs a replica set (below)
```

Env names and their meaning: `apps/api/.env.example`, `apps/web/.env.example`. `bun run check:env` checks a file without printing a value. `APP_ENV=development` opens the dev sign-in and the admin routes to anyone who can reach the API: laptop only.

### Run a replica set locally

The API uses transactions, which MongoDB runs only on a replica set. One of:

```sh
bun run dev:mongo start       # no Docker; also stop, status, uri, shell, reset --yes
docker compose up -d mongo    # Docker; from your machine use mongodb://127.0.0.1:27017/?directConnection=true
```

Tests read `TEST_MONGODB_URI` only and create and delete `showbug_test_*` databases.

## AWS: three environments on one machine

Account profile `personal3`, region ap-south-1. EC2 `showbug-api` (t4g.small, Elastic IP, no SSH: access is SSM). Docker on the box: one `mongo`, one `caddy`, and `api-<env>` + `web-<env>` per environment.

| Env | API | Web | `APP_ENV` | Database | S3 prefix |
|---|---|---|---|---|---|
| dev | `https://dev-api.13-203-165-16.sslip.io` | `https://dev.13-203-165-16.sslip.io` | `dev` | `showbug_dev` | `showbug/dev` |
| preprod | `https://preprod-api.13-203-165-16.sslip.io` | `https://preprod.13-203-165-16.sslip.io` | `preprod` | `showbug_preprod` | `showbug/preprod` |
| prod | `https://13-203-165-16.sslip.io` | `https://app.13-203-165-16.sslip.io` | `production` | `showbug_app` | `showbug/prod` |

All three are production-grade: no dev sign-in, no open admin routes, S3 storage, migrations required. Caddy also answers `api.showbugai.com` and `app.showbugai.com` (prod) once those DNS A records point at the Elastic IP.

### Deploy

```sh
export AWS_PROFILE=personal3
scripts/aws-secrets-bootstrap.sh          # once, and after a key name is added to it
scripts/builds.sh list                    # recent builds, and which environments each passed
scripts/deploy-api-aws.sh dev 42          # build 42 to dev; then preprod, then prod
scripts/deploy-api-aws.sh prod 42 api     # the API of build 42 only; the web keeps its build and restarts with the current secret
```

Normally the **Deploy** workflow does this ([releasing.md](releasing.md)). Needs `jq` and the AWS CLI, no Docker: builds are made by the **Build** workflow and stored as image tarballs under `builds/<N>/` in the bucket. The script runs the same check as the workflow (`scripts/builds.sh check`: preprod and prod refuse branch builds, prod refuses what has not passed preprod; `--force` skips it), uploads `infra/aws/server` from your checkout with a `build.env` naming the build to `deploy/<env>/api.tgz`, and runs `infra/aws/server/deploy.sh` on the box, which: writes `/etc/showbug/<env>/{api,web}.env` (0600) from the secrets, downloads the build's tarballs and checks them against its `manifest.json`, `docker load`s them, runs migrations, replaces `api-<env>` and `web-<env>`, reloads Caddy, and waits for both to answer. Other environments keep running. A change to a secret takes effect at the next deploy of that environment. A local deploy does not write the passed markers or `environments/<env>.json`; the workflow does, after its smoke check.

The web image bakes in nothing per environment: the server reads its public URLs (`SITE_URL`, `PUBLIC_API_URL`, `APP_URL`) from `web.env` at run time, and `deploy.sh` writes them from the environment's host names unless the secret sets them. So one image can serve every environment.

### Secrets

Secrets Manager, one JSON object each: `showbug/<env>/api` and `showbug/<env>/web`. Every key name exists in every secret; an empty value means "not set". Read or change one with `aws secretsmanager get-secret-value` / `put-secret-value`; never paste a value into a chat or a ticket.

| `…/api` | Required | |
|---|---|---|
| `MONGODB_URI` | yes | external cluster (Atlas); the deploy sets the database name per env (`showbug_dev`, `showbug_preprod`, `showbug_app`) |
| `SECRETS_KEY` | yes | Fernet key that seals project secrets; rotate with `SECRETS_KEY_PREVIOUS`, never just replace |
| `OPENAI_API_KEY` | yes | voice agent and ticket summaries |
| `DEV_STORAGE_SECRET` | yes | random |
| `WAITLIST_IP_SALT` | should | random; salts the client-address hash of the per-address session limit. Without it the API logs a warning at start-up and uses `DEV_STORAGE_SECRET` |
| `DEMO_LOGIN_EMAIL`, `DEMO_LOGIN_PASSWORD_HASH` | this or Google | the single demo account; off when either is empty |
| `GOOGLE_CLIENT_ID` | this or the demo login | |
| `DASHBOARD_BASE_URL` | no | default: the env's web URL |
| `EMAIL_PROVIDER`, `EMAIL_FROM`, `EMAIL_REPLY_TO` | no | invitation email, see [Email](#email). The bootstrap fills `ses` and `Showbug <noreply@showbugai.com>`; reply-to stays empty |
| `LINEAR_API_KEY`, `LINEAR_TEAM_ID`, `TICKET_WEBHOOK_URL`, `TICKET_WEBHOOK_SECRET` | no | ticket sinks |

| `…/web` | Required | |
|---|---|---|
| `MONGODB_URI` | yes | user `showbug_<env>_web`, the waitlist database only |
| `WAITLIST_IP_SALT` | yes | random |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | no | Google sign-in |
| `APP_URL`, `SITE_URL` | no | default: the env's web URL |
| `PUBLIC_API_URL` | no | default: the env's API URL |

Demo sign-in: the password is in `showbug/demo-login` (the machine's role cannot read it). To change it, hash a new one and store the hash in each `…/api` secret:

```sh
cd apps/api && uv run python -c 'import getpass; from app.tenancy.passwords import _hash_sync; print(_hash_sync(getpass.getpass()))'
```

### Isolation and IAM

- Each environment has its own Docker network, MongoDB users limited to its own databases, data directory (`/var/lib/showbug/<env>/data`), S3 prefix and memory limit. MongoDB has no published port and requires authentication; its root password and keyfile stay on the box in `/etc/showbug/mongo`.
- The instance role may read `showbug/{dev,preprod,prod}/*`, read `deploy/*`, write `backups/*`, and use `showbug/*` in the bucket. It is one role for the whole box, so the three S3 prefixes are a naming boundary, not an IAM one.
- The bucket's CORS rule allows `PUT` from `*` (the presigned URL is the credential). Keep `CorsAllowedOrigins=*` if the storage stack is ever updated, or browser uploads stop.
- The bucket deletes every object 400 days after it was written (`RetentionDays`), builds and backups included. Organisation retention (10 to 90 days) is enforced by the worker, well before that.

### Check a deploy

```sh
curl -s https://<api>/healthz                                             # {"ok":true,"realtime":"OpenAIProvider"}
curl -s -o /dev/null -w '%{http_code}\n' https://<api>/api/v1/admin/sessions   # 404
curl -s https://<api>/api/v1/auth/methods                                 # which sign-ins are on
```

`/healthz` does not look at MongoDB, S3 or OpenAI. Logs: `aws ssm start-session --target <instance>` then `docker logs api-<env>`.

## Email

Inviting someone emails them the accept link through Amazon SES (`sesv2 SendEmail`, ap-south-1). The request only queues the email, in the same transaction as the invite; the `worker-<env>` container sends it, retrying for about 15 minutes before the invite shows **Failed** (Resend tries again). The link also stays on screen as a fallback, so a broken mail setup never blocks an invitation.

- **Identity.** `showbugai.com` is an SES identity in ap-south-1; mail is sent as `Showbug <noreply@showbugai.com>`. SES sends nothing until DKIM reads **Successful**: add the three DKIM CNAME records SES lists for the identity in Cloudflare (DNS only), then check `aws sesv2 get-email-identity --email-identity showbugai.com --query DkimAttributes.Status`. Until then each send should fail with `SES MessageRejected` (the usual answer for an unverified identity) and invites show Failed.
- **Sandbox.** A new SES account may send only to verified addresses, 200 a day. Verify the addresses you test with, or request production access (SES console, Account dashboard) before inviting real people.
- **Permission.** There are no keys: boto3 uses the instance role. The role `showbug-api-ec2` is not in a template, so add this once (it allows one action, on one identity, for one sender address):

  ```sh
  export AWS_PROFILE=personal3 AWS_REGION=ap-south-1
  ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
  aws iam put-role-policy --role-name showbug-api-ec2 --policy-name showbug-ses-send --policy-document "{
    \"Version\": \"2012-10-17\",
    \"Statement\": [{
      \"Effect\": \"Allow\", \"Action\": \"ses:SendEmail\",
      \"Resource\": \"arn:aws:ses:ap-south-1:$ACCOUNT:identity/showbugai.com\",
      \"Condition\": {\"StringEquals\": {\"ses:FromAddress\": \"noreply@showbugai.com\"}}
    }]
  }"
  ```

- **Settings.** `EMAIL_PROVIDER` is `ses` (the default when `APP_ENV` is anything but `development` or `test`) or `log`; `EMAIL_FROM` must be on the verified identity; `EMAIL_REPLY_TO` and `SES_REGION` are optional. `log` is for a laptop: it prints the whole message, link included, to the API log. Outside development it refuses to send, so a deployment set to `log` shows Failed instead of losing mail or logging links.
- **Limits.** One email per address a minute and five an hour, and 50 an hour per organisation (`app/mail/jobs.py`); past that the invite or Resend answers 429.
- **Watch it.** `docker logs worker-<env>` has one JSON line per email (`"msg": "email"` with `outcome` sent, retry, dead or cancelled), never the address or the link. Jobs are in the `email_jobs` collection; one stuck as `pending` with a `last_error` is being retried, `dead` is given up on. Delivery is at least once: a crash between SES accepting a message and the job being marked sent can send it twice.

## Backups and a restore drill

Use the cluster's own backups (Atlas: cloud backups on M10+). For a manual copy, `scripts/backup-mongo.sh` from any machine that can reach the cluster.

`scripts/backup-mongo.sh` and `scripts/restore-mongo.sh` run with a dry run and a confirmation before any restore; `infra/mongo/compare-restore.js` compares a restored copy with its source. Restore into a scratch database first, never over a live one.

## Rollback

- Code: deploy the previous build ([releasing.md](releasing.md#roll-back)). The box also keeps the version before the running one as `showbug-api:<env>-prev` and `showbug-web:<env>-prev`, which an automatic rollback starts.
- Database: migrations are forward-only; fix forward or restore a backup.
- Secrets: Secrets Manager keeps the previous version (`AWSPREVIOUS`).

## See also

`infra/aws/README.md` (storage stack), `docs/tenancy.md`, `docs/sdk-api.md`, `docs/s3-storage.md`, `docs/tickets.md`, `docs/pilot-onboarding.md`.
