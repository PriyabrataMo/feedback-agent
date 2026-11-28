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
scripts/deploy-api-aws.sh dev             # then preprod, then prod
scripts/deploy-api-aws.sh prod --no-web   # API only; the web container restarts with the current secret
```

Needs Docker locally (the web image is built on your machine, never on the box), `jq` and the AWS CLI. The script uploads `deploy/<env>/{api.tgz,web.tar.gz}` to the bucket and runs `infra/aws/server/deploy.sh` on the box, which: writes `/etc/showbug/<env>/{api,web}.env` (0600) from the secrets, makes sure that environment's MongoDB users exist, builds the API image, runs migrations, replaces `api-<env>` and `web-<env>`, reloads Caddy, and waits for both to answer. Other environments keep running. A change to a secret takes effect at the next deploy of that environment.

The web image bakes in `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_SITE_URL`, so each environment has its own image. To build prod for the real domains: `PUBLIC_API_ORIGIN=https://api.showbugai.com PUBLIC_WEB_ORIGIN=https://app.showbugai.com scripts/deploy-api-aws.sh prod`, and set `APP_URL` and `DASHBOARD_BASE_URL` in the prod secrets.

### Secrets

Secrets Manager, one JSON object each: `showbug/<env>/api` and `showbug/<env>/web`. Every key name exists in every secret; an empty value means "not set". Read or change one with `aws secretsmanager get-secret-value` / `put-secret-value`; never paste a value into a chat or a ticket.

| `…/api` | Required | |
|---|---|---|
| `MONGODB_URI` | yes | user `showbug_<env>`, on-box MongoDB; the deploy creates the user from it |
| `SECRETS_KEY` | yes | Fernet key that seals project secrets; rotate with `SECRETS_KEY_PREVIOUS`, never just replace |
| `OPENAI_API_KEY` | yes | voice agent and ticket summaries |
| `DEV_STORAGE_SECRET` | yes | random |
| `DEMO_LOGIN_EMAIL`, `DEMO_LOGIN_PASSWORD_HASH` | this or Google | the single demo account; off when either is empty |
| `GOOGLE_CLIENT_ID` | this or the demo login | |
| `DASHBOARD_BASE_URL` | no | default: the env's web URL |
| `LINEAR_API_KEY`, `LINEAR_TEAM_ID`, `TICKET_WEBHOOK_URL`, `TICKET_WEBHOOK_SECRET` | no | ticket sinks |

| `…/web` | Required | |
|---|---|---|
| `MONGODB_URI` | yes | user `showbug_<env>_web`, the waitlist database only |
| `WAITLIST_IP_SALT` | yes | random |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | no | Google sign-in |
| `APP_URL` | no | default: the env's web URL |

Demo sign-in: the password is in `showbug/demo-login` (the machine's role cannot read it). To change it, hash a new one and store the hash in each `…/api` secret:

```sh
cd apps/api && uv run python -c 'import getpass; from app.tenancy.passwords import _hash_sync; print(_hash_sync(getpass.getpass()))'
```

### Isolation and IAM

- Each environment has its own Docker network, MongoDB users limited to its own databases, data directory (`/var/lib/showbug/<env>/data`), S3 prefix and memory limit. MongoDB has no published port and requires authentication; its root password and keyfile stay on the box in `/etc/showbug/mongo`.
- The instance role may read `showbug/{dev,preprod,prod}/*`, read `deploy/*`, write `backups/*`, and use `showbug/*` in the bucket. It is one role for the whole box, so the three S3 prefixes are a naming boundary, not an IAM one.
- The bucket's CORS rule allows `PUT` from `*` (the presigned URL is the credential). Keep `CorsAllowedOrigins=*` if the storage stack is ever updated, or browser uploads stop.
- The bucket deletes every object after 30 days, backups included.

### Check a deploy

```sh
curl -s https://<api>/healthz                                             # {"ok":true,"realtime":"OpenAIProvider"}
curl -s -o /dev/null -w '%{http_code}\n' https://<api>/api/v1/admin/sessions   # 404
curl -s https://<api>/api/v1/auth/methods                                 # which sign-ins are on
```

`/healthz` does not look at MongoDB, S3 or OpenAI. Logs: `aws ssm start-session --target <instance>` then `docker logs api-<env>`.

## Backups and a restore drill

On the box (through SSM), to the bucket:

```sh
docker exec -e ROOT_PW="$(cat /etc/showbug/mongo/root.pw)" mongo sh -c \
  'mongodump --quiet -u root -p "$ROOT_PW" --authenticationDatabase admin --db showbug_app --archive --gzip' \
  | aws s3 cp - s3://<bucket>/backups/showbug_app-$(date -u +%Y%m%dT%H%M%SZ).archive.gz
```

Nothing schedules this yet. `scripts/backup-mongo.sh` and `scripts/restore-mongo.sh` do the same from a machine that can reach the database, with a dry run and a confirmation before any restore; `infra/mongo/compare-restore.js` compares a restored copy with its source. Restore into a scratch database first, never over a live one.

## Rollback

- Code: deploy the previous commit with the same command.
- Database: migrations are forward-only; fix forward or restore a backup.
- Secrets: Secrets Manager keeps the previous version (`AWSPREVIOUS`).

## See also

`infra/aws/README.md` (storage stack), `docs/tenancy.md`, `docs/sdk-api.md`, `docs/s3-storage.md`, `docs/tickets.md`, `docs/pilot-onboarding.md`.
