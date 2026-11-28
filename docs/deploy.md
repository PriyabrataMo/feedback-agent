# Deploying Showbug: local setup, MongoDB, Fly, Vercel, backups

Runbook for the founder and one other engineer. Written on 2026-10-25, on a Mac, with no account on Atlas, Fly, Vercel, AWS or OpenAI, no Docker daemon and no `flyctl`. Whatever touches those services is UNVERIFIED and says so. Where this file and a vendor's current documentation disagree, the vendor is right: fix this file.

| Mark | Meaning |
|---|---|
| (verified) | run on 2026-10-25 against local processes only: a scratch `mongod`, the real MongoDB Database Tools, `uvicorn` on a scratch port. Not against Atlas, Fly, Vercel, AWS or OpenAI |
| (code) | read in the file named next to it, not run |
| UNVERIFIED | not run: it needs an account, a Docker daemon, `flyctl` or a program the author did not have. Treat the command as a draft and read the tool's own `--help` before you run it |

Placeholders: `<API_ORIGIN>` the API with scheme (`https://api.<your-domain>`); `<WEB_ORIGIN>` the Vercel site that serves `/sdk/loader.js`; `<PARTNER_ORIGIN>` one origin of a partner's app; `<PUBLIC_KEY>` a project's `pk_...`; `<BUCKET>`, `<REGION>`, `<PREFIX>` the AWS stack outputs; `CLUSTER` the Atlas host name; `ORG_ID` and `PROJECT_ID` the ids the operator CLI prints; `<your-domain>` the domain you own. Run commands from the repo root unless a block starts with `cd`.

## State of the code on 2026-10-25

Read this before you deploy anything. (code) `apps/api/app/main.py` still builds the API with the built-in demo project and keeps sessions in SQLite under `DATA_DIR`. It does not read `APP_ENV` or MongoDB, so the production start-up checks in `apps/api/app/state.py` do not run, and `/healthz` does not look at the database. A container started with only `APP_ENV=production` and `DATA_DIR` set starts and answers `GET /healthz` with 200 (verified, natively). The production steps below are written for the API as it is meant to be once `main.py` uses `state.py`. The pilot gates G0 to G4 in `docs/pilot-onboarding.md` (section 0) say what must be true before a partner uses a deployment; G1 and G2 were not true that day. `apps/api/app/cli.py` (the operator CLI) did not exist either, so every `app.cli` command below is UNVERIFIED.

## What runs where

| Piece | Runs on | Its configuration |
|---|---|---|
| Landing page, waitlist, `/sdk/loader.js`, `/sdk/session.js` | Vercel, project root `apps/web` | Vercel environment variables |
| API (FastAPI; the ticket worker runs inside it) | Fly.io, exactly one machine | `[env]` in `apps/api/fly.toml`, and Fly secrets |
| Tenant data: orgs, projects, keys, sessions, audit log | MongoDB Atlas, database `showbug_app` | users and URIs, below |
| Waitlist | MongoDB, database `showbug` (the same cluster or another) | Vercel `MONGODB_URI` |
| Recordings and event logs | S3 bucket from `infra/aws/storage.cfn.yaml` | `S3_*` and the AWS key, Fly secrets |
| Voice agent | OpenAI Realtime, reached by the partner's browser with a short-lived token the API mints | `OPENAI_API_KEY`, a Fly secret |
| Tickets | Linear or a webhook, chosen per project | the tracker token, a Fly secret |

How one report travels (`docs/architecture.md`, `docs/sdk-api.md`, `infra/aws/README.md`):

1. The partner's page loads `<WEB_ORIGIN>/sdk/loader.js`. Its `data-api` attribute names `<API_ORIGIN>`.
2. The browser calls the API with the project's public key. The API checks the key and the page's `Origin`, and returns what the browser needs for the voice session and for uploads.
3. The browser talks to OpenAI directly, puts recording chunks into S3 with presigned URLs, and sends page events to the API, which writes them to S3.
4. When the session ends, the worker inside the API summarises it and opens a ticket in the project's tracker.

So four hosts must be reachable from the partner's page: `<WEB_ORIGIN>`, `<API_ORIGIN>`, the S3 bucket and OpenAI. The first has no setting for who may load it, the API allows the origins listed per project, and the bucket allows the origins in the stack's `CorsAllowedOrigins`.

## Decisions to make first

| Decision | Suggested | Where it lands |
|---|---|---|
| Atlas tier | M10 or above for production: it has cloud backups; the free M0 has none (UNVERIFIED) | Atlas |
| Region | AWS us-east-1 for Atlas and the S3 bucket, Fly `iad` | `primary_region` in `apps/api/fly.toml`, `<AWS_REGION>` |
| Atlas network access | `0.0.0.0/0` together with the long random passwords below, until you have fixed egress addresses for Fly (UNVERIFIED that Fly offers them) | Atlas, Network Access |
| Environments | one Atlas cluster per environment: the role and user names are fixed per cluster | Atlas |
| Fly app name | `showbug-api`; app names are global, so change `app` in `apps/api/fly.toml` if it is taken | `fly.toml`, every `fly` command here |
| Machine size | `shared-cpu-1x`, 512 MB; a starting point, not a measurement | `[[vm]]` in `fly.toml` |
| Backup user | create `showbug_backup` | Atlas |
| Who restores | an administrator, or a temporary `readWrite` user scoped to the drill database | Atlas |
| Domain | web on the apex or `www`, API on `api.<your-domain>` | DNS |
| OpenAI spend cap | set a monthly limit before the first partner | OpenAI dashboard |

## Order of work

1. [Prerequisites](#prerequisites) and [Quick start](#quick-start): a working local stack.
2. [MongoDB Atlas](#mongodb-atlas): cluster, roles, users, network access.
3. The AWS stack in `infra/aws/README.md`: bucket, access key, CORS origins.
4. [Environment variables](#environment-variables): the secrets files, then `check:env` until it is green.
5. [Migrations and the operator CLI](#migrations-and-the-operator-cli): `migrate`, `verify`.
6. [Deploy the API](#deploy-the-api), then [Deploy the web app](#deploy-the-web-app), then [Domains and DNS](#domains-and-dns).
7. [Backups and a restore drill](#backups-and-a-restore-drill) before the first partner.
8. [Go-live checklist](#go-live-checklist).

## Prerequisites

| Tool | Version | Used for | Install |
|---|---|---|---|
| bun | 1.2.0 or newer | workspace install, the root scripts | `brew install oven-sh/bun/bun` |
| uv | 0.5.0 or newer | the API's Python environment (it fetches Python 3.12 if you have none) | `brew install uv` |
| node | 20.9.0 or newer | Next.js | `brew install node` |
| openssl | any | random values | ships with macOS |
| mongod | 8.x | the local replica set (or use Docker) | `brew tap mongodb/brew && brew install mongodb-community` (UNVERIFIED), or the tarball from mongodb.com with `MONGOD_BIN` set (verified, 8.0.34) |
| mongosh | any | `dev:mongo shell`, `create-users.js`, `compare-restore.js` | `brew install mongosh` |
| MongoDB Database Tools | 100.3.0 or newer | `backup:mongo`, `restore:mongo` | `brew tap mongodb/brew && brew trust mongodb/brew && brew install mongodb-database-tools`; leave out `brew trust` on a Homebrew that has no such command |
| flyctl | current | deploying the API | `brew install flyctl` (UNVERIFIED) |
| aws CLI | v2 | the storage stack | `infra/aws/README.md` |
| docker | optional | `docker-compose.yml`, the API image | Docker Desktop or another engine |

The Database Tools were run (verified) from the vendor's archive, version 100.19.1, not from Homebrew. The scripts print the install line when the tool is missing.

Accounts you need: MongoDB Atlas, Fly.io, Vercel, AWS, OpenAI, and a DNS provider for `<your-domain>`. Nothing here creates them.

## Quick start

```sh
bun run setup        # tools, dependencies, env files, MongoDB, SDK bundle, migrations
bun run dev:all      # MongoDB replica set, API on :8000, web on :3000; Ctrl-C stops what it started
```

`bun run setup` is safe to run again and never edits an env file that already exists. It creates `apps/api/.env` and `apps/web/.env.local` from their `.env.example` files only when they are missing (mode 600, with a random `SECRETS_KEY` and `WAITLIST_IP_SALT`), and it skips the migration step while `apps/api/app/cli.py` does not exist. `bun run dev:all` refuses, and starts and stops nothing, when a port is held or a Next dev server is already running for `apps/web`.

| Command | What it does |
|---|---|
| `bun run setup` | first-time setup. Options after `--`: `--check` (change nothing, report), `--dry-run` (print the steps), `--skip-sdk` |
| `bun run dev:all` | the local stack. Options after `--`: `--dry-run`, `--no-api`, `--no-web`, `--no-mongo`, `--mongo`, `--keep-mongo`. Environment: `API_PORT`, `WEB_PORT`, `MONGO_PORT`, `MONGO_DATA_DIR`, `API_ENV_FILE` |
| `bun run dev:mongo start` | the local replica set alone; also `stop`, `status`, `uri`, `shell`, `reset --yes` |
| `bun run check:env -- ...` | checks an environment without printing a value; see [Environment variables](#environment-variables) |
| `bun run backup:mongo -- --db NAME` | dump one database; see [Backups and a restore drill](#backups-and-a-restore-drill) |
| `bun run restore:mongo -- ARCHIVE ...` | restore an archive, after a dry run |
| `bun run test:api` | the API tests (they need a replica set, below) |

`bun run` forwards what follows the script name to the script. Put `--` before an option that starts with a dash (`bun run setup -- --check`). A script that starts with `cd` keeps that directory for its arguments: relative paths given to `check:env` resolve from `apps/api`, so give it absolute paths or `~/...`.

(verified) with bun 1.3.10 and stand-ins for the slow steps. UNVERIFIED: the real `bun install`, `uv sync --locked` and `build:sdk` inside `setup`, and the real Next dev server under `dev:all`. They were not run on the shared checkout while this was written.

Notes for local development:

- `apps/api/.env` starts with `MONGODB_URI` commented out. `dev:all` and the migration step of `setup` supply the local replica set's URI to the API process they start. If you start the API yourself (`bun run dev:api`), set `MONGODB_URI` in that file to the output of `bun run dev:mongo uri`.
- The built-in dev project only allows the origins `http://localhost:3000` and `http://127.0.0.1:3000` (code: `apps/api/app/projects.py`), so keep `WEB_PORT` at 3000 when you use `/demo`.
- `/demo` talks to the API at `NEXT_PUBLIC_API_URL`, `http://localhost:8000` unless you set it. The value is baked in at build time. `/demo` and `/dashboard` answer 404 on Vercel (code: `apps/web/src/proxy.ts` checks `VERCEL === "1"`).

## Run a replica set locally

The API keeps everything in MongoDB and uses multi-document transactions. MongoDB runs those only on a replica set, so even a laptop needs one; a single node is enough. A plain `mongod` is a standalone server and is refused (code: `Mongo.connect`, which points here, and the test harness). Atlas is always a replica set. Pick one of the two ways below, not both: they use the same default port.

### A. Without Docker (verified)

```sh
bun run dev:mongo start         # first run initiates the set; later runs only check it
bun run dev:mongo uri           # mongodb://127.0.0.1:27017/?replicaSet=rs0
bun run dev:mongo status        # exit 0 running and PRIMARY, 1 stopped, 2 port held by something else, 3 running but not PRIMARY
bun run dev:mongo shell         # mongosh; a PyMongo prompt if mongosh is not installed
bun run dev:mongo stop
bun run dev:mongo reset --yes   # stop it and delete its data
```

It needs `mongod` on `PATH` or `MONGOD_BIN`. Data lives in `<repo>/.data/mongo` (git-ignored), the log and pid file beside it. The set listens on 127.0.0.1 only and has no authentication. It never touches a `mongod` it did not start: if the port is taken it says by what and stops.

Environment, all optional: `PORT` (27017), `DATA_DIR`, `MONGOD_BIN`, `MONGOSH_BIN` (set to an empty string to use the PyMongo fallback), `WAIT_SECS` (30), `WT_CACHE_GB` (0.5). `PORT` and `DATA_DIR` are common names: unset them if your shell exports them for something else. Example on another port: `PORT=27018 bun run dev:mongo start`. `dev:all` and `setup` take `MONGO_PORT` and `MONGO_DATA_DIR` instead and pass them on.

### B. With Docker (config verified; runtime UNVERIFIED, no daemon was available)

```sh
docker compose up -d mongo                 # MongoDB only, a one-node replica set, data in the volume mongo-data
docker compose --profile full up --build   # MongoDB and the API in a container, on 127.0.0.1:8000
docker compose down                        # stop; the data stays
docker compose down -v                     # stop and delete the data
```

A replica set tells its clients the host name it was initiated with. Here that is `mongo`, which exists only inside the compose network, so there are two addresses for the same database:

| From | `MONGODB_URI` |
|---|---|
| your machine (`apps/api/.env`, `apps/web/.env.local`) | `mongodb://127.0.0.1:27017/?directConnection=true` |
| a container in the compose project | `mongodb://mongo:27017/?replicaSet=rs0` |

Without `directConnection=true` the driver follows the replica set's own host name and fails to find `mongo`. `MONGO_PORT=27018 docker compose up -d mongo` and `API_PORT=8100 docker compose --profile full up` move the published ports. The `api` service passes `OPENAI_API_KEY`, `REALTIME_MODEL`, `REALTIME_VOICE`, `SECRETS_KEY`, the ticket variables and `DASHBOARD_BASE_URL` on from the shell that runs `docker compose`, or from a `.env` file next to `docker-compose.yml`, and leaves them undefined when they are not set (verified with `docker compose config`). The compose file is for development: MongoDB runs without authentication.

### Tests

```sh
bun run test:api                                              # starts a throwaway replica set if mongod is on PATH (or MONGOD_BIN)
TEST_MONGODB_URI="$(bash scripts/dev-mongo.sh uri)" bun run test:api   # or use one that is already running
```

(code: `apps/api/tests/mongo_harness.py`) The tests read `TEST_MONGODB_URI` only, never `MONGODB_URI`. They create databases named `showbug_test_<hex>` and delete them. A URI that contains `mongodb+srv://`, `.mongodb.net`, `.cosmos.azure.com` or `.docdb.amazonaws.com` is refused unless `TEST_MONGODB_ALLOW_REMOTE=1`; set that only for a cluster that exists for tests. With neither a URI nor a `mongod` the database tests are skipped locally and fail when `CI` is set.

## Environment variables

Names and rules only; no value is written in this file. (code) `apps/api/app/config.py`, `apps/api/app/worker/settings.py`, `apps/api/app/projects.py`, `apps/api/app/state.py`. Anything but `development` or `test` in `APP_ENV` counts as production, a typo or an empty string included, so a mistake fails closed.

### API

| Name | Production | Default | Notes |
|---|---|---|---|
| `APP_ENV` | `production` | `development` | already set in `fly.toml` and in the image |
| `MONGODB_URI` | required | none | a replica set; the `showbug_api` user in production |
| `MONGODB_DB` | set it to `showbug_app` | `showbug_dev` (development), `showbug_app` (production) | never `showbug`, which is the waitlist's database: the API refuses it |
| `SECRETS_KEY` | required | development derives one from `DEV_STORAGE_SECRET` | a Fernet key that seals each project's tracker secret |
| `SECRETS_KEY_PREVIOUS` | only while rotating | none | the old key, until `reencrypt` has run; a comma-separated list is allowed |
| `OPENAI_API_KEY` | required | none | without it the agent is a mock |
| `REALTIME_MODEL` | no | `gpt-realtime` | |
| `REALTIME_VOICE` | no | `marin` | |
| `STORAGE_BACKEND` | `s3` | `local` | `local` or `s3` |
| `S3_BUCKET`, `S3_REGION` | required with `s3` | none | stack outputs `BucketName`, `BucketRegion`; the region must be the bucket's |
| `S3_KEY_PREFIX` | set it | empty | must equal the stack's `KeyPrefix` (`showbug`), or the first upload fails with `AccessDenied` |
| `S3_ENDPOINT_URL` | leave unset | none | only for MinIO, R2 or localstack |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | required with `s3` | none | boto3's default credential chain; not part of `Settings`. The key from `infra/aws/README.md`, "Create the access key" |
| `DEV_STORAGE_SECRET` | a random value | `dev-only-secret` | signs the local-disk storage routes, which the API still serves |
| `DATA_DIR` | no | `apps/api/.data`; `/data` in the image | SQLite sessions and local objects |
| `DASHBOARD_BASE_URL` | an https URL | `http://localhost:3000` | the ticket links to `{base}/dashboard/{session_id}`. No dashboard is served on Vercel yet (`/dashboard` is 404 there), so the link is dead; use `<WEB_ORIGIN>` for now |
| `OPENAI_BASE_URL` | no | `https://api.openai.com/v1` | |
| `TICKET_SUMMARY_MODEL` | no | `gpt-4o-mini` | |
| `TICKET_WORKERS` | no | `2` | a whole number, 1 or more |
| `LINEAR_API_KEY` | when a project's sink is Linear | none | a project's sink stores only the NAME of the variable that holds its token; the worker reads that variable at ticket time (code: `apps/api/app/tickets/registry.py`) |
| `TICKET_WEBHOOK_SECRET` | when a project's sink is a webhook | none | same rule |
| `LINEAR_TEAM_ID`, `LINEAR_LABEL_IDS`, `TICKET_WEBHOOK_URL` | no | none | feed only the built-in dev project (`projects.py`). A real project keeps these in its own sink. Linear needs both key and team id and wins over the webhook |
| `FORWARDED_ALLOW_IPS` | later | `127.0.0.1` | uvicorn trusts `X-Forwarded-*` only from these addresses; see the comment in `fly.toml`. Nothing in the API uses the client address yet |

### Web (`apps/web`)

| Name | Production | Default | Notes |
|---|---|---|---|
| `MONGODB_URI` | required | none | the `showbug_waitlist` user, database `showbug` |
| `MONGODB_DB` | leave unset | `showbug` | an empty value breaks the fallback; never the API's database |
| `WAITLIST_IP_SALT` | required | none | `openssl rand -hex 32`. Reuse the value the live landing page already has; a new one only resets what the waitlist remembers about addresses |
| `NEXT_PUBLIC_API_URL` | leave unset | `http://localhost:8000` | local `/demo` only; inlined at build time |

`NODE_ENV` and `VERCEL` are set by Next and Vercel.

### Scripts and tests only

`MONGO_PORT`, `MONGO_DATA_DIR`, `PORT`, `DATA_DIR`, `MONGOD_BIN`, `MONGOSH_BIN`, `WAIT_SECS`, `WT_CACHE_GB`, `API_PORT`, `WEB_PORT`, `API_ENV_FILE`, `WEB_ENV_FILE`, `API_ENV_EXAMPLE`, `WEB_ENV_EXAMPLE` (`dev:*`, `setup`); `BACKUP_DIR`, `MONGODUMP_BIN`, `MONGORESTORE_BIN`, `CONFIRM_DB` (backup and restore); `MONGODB_ADMIN_URI`, `SHOWBUG_*_PASSWORD`, `SHOWBUG_DB` (`create-users.js`); `SRC_URI`, `SRC_DB`, `DST_URI`, `DST_DB` (`compare-restore.js`); `TEST_MONGODB_URI`, `TEST_MONGODB_ALLOW_REMOTE` (tests); `NO_COLOR`.

### Empty is not the same as unset

(code: `config.py`) These are read as `os.environ.get(NAME, default)`: an empty value overrides the default. `APP_ENV`, `DATA_DIR`, `DEV_STORAGE_SECRET`, `REALTIME_MODEL`, `REALTIME_VOICE`, `DASHBOARD_BASE_URL`, `OPENAI_BASE_URL`, `TICKET_SUMMARY_MODEL`, `TICKET_WORKERS`. These treat empty as unset: `OPENAI_API_KEY`, `SECRETS_KEY`, `SECRETS_KEY_PREVIOUS`, `S3_*`, `MONGODB_URI`, `MONGODB_DB`, `STORAGE_BACKEND`. To get a default, leave the name out; do not set it to nothing.

The API reads `apps/api/.env` for every variable that is not already exported (code: `Settings.from_env()` loads that fixed path). So a production command run from a shell that exports only some variables silently takes the rest from the development file. That is why the production file below sets `MONGODB_DB` explicitly, and why every production command here runs in a subshell that exports the whole file.

### Secrets files

Keep production values in files outside the repo, readable by you only, and never in a command line, a chat or a ticket.

```sh
mkdir -p ~/secrets/showbug && chmod 700 ~/secrets/showbug
```

| File | Holds | Used for |
|---|---|---|
| `prod-api.env` | the API's whole environment | `check:env`, Fly secrets, `verify`, `create-org` and the other CLI commands |
| `prod-web.env` | `MONGODB_URI` of `showbug_waitlist`, `WAITLIST_IP_SALT` | `check:env`, the Vercel settings |
| `prod-migrator.env` | `MONGODB_URI` of `showbug_migrator` | `migrate` only |
| `prod-operator.env` | `MONGODB_URI` of `showbug_operator` (optional) | `delete-org` only |
| `prod-backup.env` | `MONGODB_URI` of `showbug_backup` (optional) | backups, and the source side of the drill comparison |
| `drill.env` | `MONGODB_URI` of the temporary drill user | the restore drill only |

Rules for the files: one `NAME='value'` per line, with single quotes, so that the same file works with `. file` in the shell and with the `--env-file` of `check:env`. A value with a `&`, `?`, `$` or a space is safe that way; a value with a single quote in it is not, and none of these values has one. Generated values (Fernet key, hex) need no encoding. A password in a connection string must be percent-encoded if it holds anything but letters, digits and `._~-`; the passwords below never do.

Create the two files with the random values filled in and the rest left empty. `set -C` makes the shell refuse to overwrite an existing file, `umask 077` gives mode 600, and nothing secret goes through a command line.

```sh
( umask 077; set -C
  key=$(cd apps/api && uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())') || exit 1
  dev=$(openssl rand -hex 24) || exit 1
  [ -n "$key" ] && [ -n "$dev" ] || exit 1
  cat > ~/secrets/showbug/prod-api.env <<EOF
APP_ENV='production'
MONGODB_URI=''
MONGODB_DB='showbug_app'
SECRETS_KEY='$key'
OPENAI_API_KEY=''
STORAGE_BACKEND='s3'
S3_BUCKET=''
S3_REGION=''
S3_KEY_PREFIX='showbug'
AWS_ACCESS_KEY_ID=''
AWS_SECRET_ACCESS_KEY=''
DEV_STORAGE_SECRET='$dev'
DASHBOARD_BASE_URL=''
EOF
)

( umask 077; set -C
  salt=$(openssl rand -hex 32) || exit 1
  [ -n "$salt" ] || exit 1
  cat > ~/secrets/showbug/prod-web.env <<EOF
MONGODB_URI=''
WAITLIST_IP_SALT='$salt'
EOF
)
```

Fill in the empty values with an editor as you get them: the Atlas URI of `showbug_api`, the OpenAI key, the AWS stack outputs and key, the dashboard URL, and the waitlist URI. The Fernet key is the one that seals project secrets: keep a second copy where you keep your password manager entries, because a lost key makes every sealed tracker token unreadable.

The other files take one value, which you type with the input hidden (the URI never appears on the screen or in the history):

```sh
showbug_uri() {   # showbug_uri FILE USER: ask for a URI with the input hidden, write FILE (a new file, mode 600)
  ( umask 077; set -C
    printf 'MongoDB URI of %s (input is hidden): ' "$2"
    IFS= read -rs uri; echo
    [ -n "$uri" ] || { echo 'empty: nothing written' >&2; exit 1; }
    printf "MONGODB_URI='%s'\n" "$uri" > ~/secrets/showbug/"$1" )
}
showbug_uri prod-migrator.env showbug_migrator
showbug_uri prod-backup.env showbug_backup
```

### Check an environment

```sh
bun run check:env -- --env production \
  --env-file ~/secrets/showbug/prod-api.env \
  --web-env-file ~/secrets/showbug/prod-web.env --connect
```

It prints one line per check (`PASS`, `WARN` or `FAIL`), names and notes only, and exits 1 only when something FAILs. `--env-file` replaces `apps/api/.env`; the web side reads a file only, never the process environment. A variable already exported in your shell wins over the file (python-dotenv's rule), so run it in a fresh terminal tab. `--connect` also pings both URIs: the API's must be a replica set, the web's may be a single server. It needs your machine on the Atlas access list; leave `--connect` out to check the files alone. `--no-dotenv` skips `apps/api/.env` when you do not use `--env-file`. Run `cd apps/api && uv run python ../../scripts/env_check.py --help` for the rest.

Output for a good production file, with fake values (verified):

```text
Showbug environment check: production
  api: process environment + --env-file
  web: --web-env-file

PASS  api  APP_ENV               production-like
PASS  api  MONGODB_URI           set, well formed, not localhost
PASS  api  MONGODB_DB            not the waitlist database
PASS  api  SECRETS_KEY           set, a valid Fernet key
PASS  api  SECRETS_KEY_PREVIOUS  not set: no key rotation in progress
PASS  api  OPENAI_API_KEY        set
PASS  api  STORAGE_BACKEND       s3
PASS  api  S3_BUCKET, S3_REGION  both set
PASS  api  S3_KEY_PREFIX         set
PASS  api  AWS credentials       a credential source is visible
PASS  api  DEV_STORAGE_SECRET    not the default
PASS  api  DASHBOARD_BASE_URL    https, not localhost
PASS  api  ticket sink           no environment sink: tickets go to each project's own sink
PASS  web  MONGODB_URI           set, well formed, not localhost
PASS  web  MONGODB_DB            unset (uses "showbug") or "showbug"
PASS  web  WAITLIST_IP_SALT      set

0 FAIL, 0 WARN, 16 PASS
```

A bad file shows lines such as `FAIL  api  MONGODB_DB  is "showbug": the waitlist owns that database. Use showbug_app (production) or showbug_dev` and `FAIL  api  SECRETS_KEY  not set: required outside development. Generate one: python -m app.cli gen-key`. With `--connect` a good URI adds `PASS  api  connect  reachable, and it is a replica set (or a sharded cluster)`; a wrong password gives `FAIL  api  connect  the server refused the command: OperationFailure, code 18`; a host that is unreachable gives `FAIL  api  connect  could not connect: ServerSelectionTimeoutError` (verified against a scratch replica set; the same messages from Atlas are UNVERIFIED). A freshly created `prod-api.env` fails on exactly the values you have not filled in yet.

## MongoDB Atlas

UNVERIFIED throughout: no Atlas account was available. The roles and users were built and tested on a self-managed `mongod --auth --replSet rs0`, and the menu names below come from memory of the Atlas UI. Where Atlas differs, follow Atlas and keep the privileges.

1. Create the cluster. M10 or above for production (backups, below). The cloud provider and region should match the Fly region and the S3 bucket. If the waitlist's cluster already exists you can put the API's database in it (database `showbug_app` beside `showbug`) or start a new one; the user names below are fixed per cluster, so a second environment needs its own cluster.
2. Create the roles and users. Print what to enter:

   ```sh
   python3 infra/mongo/gen_roles.py --table
   ```

   It lists three custom roles (create them first, parents before children: `showbugMigrator`, `showbugApi`, then `showbugOperator`, which inherits `showbugApi`) and five users. In the Atlas UI that is Database Access, Custom Roles, then Database Access, Add New Database User, with "Password" as the method. `python3 infra/mongo/gen_roles.py` needs Python 3.12 or newer and nothing else. UNVERIFIED: that the shell may not create users on Atlas (so the UI is the way), whether your tier takes custom roles, and how the UI spells the action names.
3. The users (all in the `admin` database; their connection strings need `authSource=admin`):

   | User | Role | Purpose |
   |---|---|---|
   | `showbug_migrator` | `showbugMigrator` | `python -m app.cli migrate` and nothing else |
   | `showbug_api` | `showbugApi` | the running API |
   | `showbug_waitlist` | built-in `readWrite` on `showbug` | the landing page's waitlist; it cannot see the API's data |
   | `showbug_operator` | `showbugOperator` | optional: `delete-org`, which deletes audit events that no other user may delete |
   | `showbug_backup` | built-in `read` on `showbug_app` and on `showbug` | optional: `mongodump` |

   Give each a different password from `openssl rand -hex 24` (48 hex characters, no percent-encoding needed). Atlas's own generator may produce characters that must be percent-encoded in a URI; use it only if the result is letters, digits and `._~-`. If your tier refuses custom roles, the fallback is a broader built-in role; that gives up the append-only audit log and the split between schema changes and the running API, so decide it on purpose.
4. Network Access. The machines that connect are Fly (the API), Vercel (the waitlist) and your own (`migrate`, backups, `--connect`). Vercel and Fly addresses are not fixed, so the practical choice is `0.0.0.0/0` with the passwords above (a decision for you, see the table at the top); fixed egress addresses from Fly would let you narrow it (UNVERIFIED).
5. Connection strings. The host is on the cluster's Connect, Drivers page. The shape, one per user:

   ```text
   mongodb+srv://USER:PASSWORD@CLUSTER.mongodb.net/?authSource=admin&retryWrites=true&w=majority
   ```

   Atlas's DNS normally supplies `authSource` and `replicaSet` itself (UNVERIFIED); the explicit `authSource=admin` does no harm. Enter each URI with `showbug_uri` or an editor as shown under "Secrets files". The API uses database `showbug_app`, the waitlist `showbug`.
6. `bun run check:env -- ... --connect` from [Environment variables](#environment-variables). Wrong password: code 18. A timeout: your IP is not on the access list.

For a self-managed server, `infra/mongo/create-users.js` creates the same roles and users (verified on `mongod --auth --replSet rs0`). It is generated from the collection list by `gen_roles.py`; do not edit it by hand.

```sh
( export MONGODB_ADMIN_URI='mongodb://ADMIN:PASSWORD@HOST:27017/?authSource=admin&replicaSet=rs0'
  # SHOWBUG_MIGRATOR_PASSWORD, SHOWBUG_API_PASSWORD and SHOWBUG_WAITLIST_PASSWORD are required while the user does not
  # exist; SHOWBUG_OPERATOR_PASSWORD and SHOWBUG_BACKUP_PASSWORD only when you want those users
  mongosh --nodb --quiet --file infra/mongo/create-users.js )
```

It is safe to run again: it drops nothing, replaces the roles, and changes a password only when its variable is set. `SHOWBUG_DB` changes the API database (never `showbug`). Keep the passwords in the environment, from a file, not on the command line.

Adding a collection: add it to `SPECS` in `apps/api/app/db/specs.py`, add a migration, run `python3 infra/mongo/gen_roles.py`, then run `create-users.js` again (on Atlas, add the privilege to the custom role by hand). A collection that `SPECS` does not list cannot be read or written by the migrator, the API or the operator. The migrator can still create one, because creating collections is a database-level privilege; `showbug_backup` reads the whole database, so a backup includes it. CI should run `python3 infra/mongo/gen_roles.py --check`, which exits 1 when `create-users.js` is out of date.

## Migrations and the operator CLI

Production never migrates at start-up. (code: `state.py`) The production API checks that the schema is current and refuses to start otherwise, naming `python -m app.cli migrate`; development and test migrate on start. Migrations are forward-only: no down-migration exists, and one that was edited after it ran is refused (each carries a checksum). A database ahead of the running code only logs a warning.

UNVERIFIED: `apps/api/app/cli.py` did not exist on 2026-10-25. The table follows the commands the CLI is being built to, with the database user derived from the roles above. Run `cd apps/api && uv run python -m app.cli --help` first and correct this table. `docs/tenancy.md` ("Operations") plans a different set: it adds `list-orgs`, `suspend-org`, `resume-org` and `purge`, says `delete-org` only marks the organisation `deleting`, and has no `create-project` or `rotate-key`.

| Command | Database user | Notes |
|---|---|---|
| `migrate` | `showbug_migrator` | the only command that changes the schema |
| `verify` | `showbug_api` | read-only integrity check; exit 1 means findings |
| `gen-key` | none | prints a Fernet key for `SECRETS_KEY` |
| `reencrypt` | `showbug_api` | after a key rotation |
| `create-org --name N --owner-email E` | `showbug_api` | prints `ORG_ID` and a one-time invite link |
| `create-project --org ORG_ID --name N --origin URL [--origin URL ...]` | `showbug_api` | prints `PROJECT_ID` and `<PUBLIC_KEY>` |
| `rotate-key --project PROJECT_ID` | `showbug_api` | prints the new key |
| `delete-org ORG_ID` | `showbug_operator` | deletes `audit_events`, which only that role may |
| `seed-dev` | local database only | demo data |

If a command is refused with "not authorized", the CLI needs something the role does not grant: note the collection and the action, and change `SPECS` as above rather than switching to a broader user.

Run production commands in a terminal tab you close afterwards, with the files from [Environment variables](#environment-variables). `migrate` needs the migrator's URI, which replaces the API's:

```sh
( cd apps/api
  set -a; . ~/secrets/showbug/prod-api.env; . ~/secrets/showbug/prod-migrator.env; set +a
  uv run python -c "from app.config import Settings; s = Settings.from_env(); print(s.environment, s.mongodb_db, s.mongodb_uri is not None)"
  # expect: production showbug_app True. Anything else: stop.
  uv run python -m app.cli migrate )

( cd apps/api
  set -a; . ~/secrets/showbug/prod-api.env; set +a
  uv run python -m app.cli verify )         # exit 0; the other commands in the table run the same way
```

For `delete-org`, source `prod-operator.env` after `prod-api.env`, as `migrate` does with the migrator. The first block's read-back prints no secret. Run `migrate` before every deploy that carries a new migration.

## Deploy the API

What the container promises (`apps/api/Dockerfile`, code): the API listens on port 8000 on every interface; `GET /healthz` answers 200 when the process is up and does not look at MongoDB; all settings come from environment variables and the image holds no `.env` file and no secret; it runs as the non-root user `app` (uid 10001) and keeps its working files in `/data` (`DATA_DIR`); `APP_ENV` defaults to production. It is one process: the ticket worker runs inside it, and sessions are a SQLite file under `DATA_DIR`. Until sessions live in MongoDB (gate G1 in the pilot doc), `DATA_DIR` is the machine's own disk, which is replaced at each deploy, and a second machine would hold half of the sessions. So run exactly one machine. Stopping it with SIGTERM shuts uvicorn down gracefully and exits with status 143, not 0 (verified).

What was run natively (verified): the Dockerfile's two real steps, `uv sync --frozen --no-dev` and the `uvicorn app.main:create_app --factory ...` command, with `APP_ENV=production`; `/healthz` answered 200; the HEALTHCHECK one-liner passed against it and failed with nothing listening. UNVERIFIED: the image build itself, running as uid 10001, and the Linux wheels (a dry run found a prebuilt wheel for every locked package for Python 3.12 on x86_64 and aarch64, so the build should need no compiler).

### Docker, to try the image (UNVERIFIED)

```sh
docker build -t showbug-api apps/api
( set -a; . ~/secrets/showbug/prod-api.env; set +a
  docker run --rm -p 127.0.0.1:8000:8000 -v showbug-api-data:/data \
    -e APP_ENV -e MONGODB_URI -e MONGODB_DB -e SECRETS_KEY -e OPENAI_API_KEY -e STORAGE_BACKEND \
    -e S3_BUCKET -e S3_REGION -e S3_KEY_PREFIX -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY \
    -e DEV_STORAGE_SECRET -e DASHBOARD_BASE_URL showbug-api )
```

A bare `-e NAME` takes the value from your shell, so no secret reaches `ps` or the history; `-e NAME=value` would. This runs against the production database: use a development URI to try the image.

### Fly.io (UNVERIFIED: no `flyctl`, no account)

`apps/api/fly.toml` holds the app name, region, machine size, health check and `APP_ENV`; its comments mark each founder decision. It is valid TOML (verified); its Fly semantics are not tested. Secrets are not in it.

```sh
brew install flyctl && fly auth login
fly apps create showbug-api                 # the same name as `app` in apps/api/fly.toml
```

Send the secrets without a value on any command line. `fly secrets import` reads `NAME=VALUE` lines from standard input. The function below builds all the lines first and sends nothing when any of them is missing or empty; `printf` is a shell builtin, so the values stay out of `ps`, and the subshell leaves nothing behind in the tab. `--stage` keeps them until the next deploy, which is what you want while the app has no machines yet; if the flag is refused, leave it out.

```sh
( set -a; . ~/secrets/showbug/prod-api.env; set +a
  showbug_secrets() {   # NAME...: print NAME=VALUE for each; fail, printing nothing more, at the first missing or empty one
    local n v
    for n in "$@"; do
      v=$(printenv "$n") && [ -n "$v" ] || { echo "$n is missing or empty: nothing was sent" >&2; return 1; }
      printf '%s=%s\n' "$n" "$v"
    done
  }
  payload=$(showbug_secrets MONGODB_URI MONGODB_DB SECRETS_KEY OPENAI_API_KEY STORAGE_BACKEND \
    S3_BUCKET S3_REGION S3_KEY_PREFIX AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY DEV_STORAGE_SECRET DASHBOARD_BASE_URL) \
    && printf '%s\n' "$payload" | fly secrets import --stage -a showbug-api )
```

Add `LINEAR_API_KEY` or `TICKET_WEBHOOK_SECRET` to the list (and to the file) when a project's ticket sink needs them. The values here hold no space, `#` or quote, which is why plain `NAME=VALUE` lines are enough; `fly secrets list -a showbug-api` shows names only. Then apply the migrations (the production API will not start without them), and deploy from `apps/api`:

```sh
cd apps/api
fly deploy --ha=false                       # one machine; without the flag a first deploy starts two
fly scale count 1 -a showbug-api            # only if `fly status` shows more than one machine
fly status -a showbug-api
fly logs -a showbug-api
```

Run `fly deploy` in `apps/api`: the Dockerfile and its build context are there. The build runs on Fly's builder, so no local Docker is needed. After the first deploy, the checks below, in the pilot doc's words (`docs/pilot-onboarding.md`, section 0):

```sh
curl -s -o /dev/null -w '%{http_code}\n' <API_ORIGIN>/api/v1/admin/sessions   # 404. 200 = development mode: every session of every project, no login
curl -s <API_ORIGIN>/healthz                                                  # {"ok":true,"realtime":"OpenAIProvider"}. MockProvider = no OPENAI_API_KEY
```

`/healthz` says the process is up, nothing about MongoDB, S3 or OpenAI. If the machine restarts in a loop, `fly logs` shows why: a start-up `ConfigError` names the variables that are missing, never their values (code: `state.py`), and an out-of-memory kill shows as a restart with no Python error (raise `memory` in `fly.toml`, or `fly scale memory 1024`).

Behind Fly's proxy uvicorn sees every client as the proxy's address and every request as plain http. Nothing in the API uses either yet. When something does, uncomment `FORWARDED_ALLOW_IPS = "*"` in `fly.toml`. The `worker` process in `fly.toml` stays commented: the ticket worker runs inside the API process.

## Deploy the web app

All UNVERIFIED (no Vercel account). The web app is the landing page, the waitlist and the SDK files; `/demo` and `/dashboard` are 404 on Vercel by design.

Project settings (Vercel dashboard, Settings):

| Setting | Value |
|---|---|
| Root Directory | `apps/web` |
| Include source files outside of the Root Directory in the Build Step | on (the SDK sources are in `packages/sdk`) |
| Framework Preset | Next.js |
| Build Command | `bun run build` (set it explicitly: it runs `prebuild` first, which builds the SDK into `apps/web/public/sdk`) |
| Install Command | the default; if the install cannot see the workspace, `cd ../.. && bun install --frozen-lockfile` |
| Node.js Version | 22.x (Next 16 needs 20.9 or newer) |

`apps/web/public/sdk/` is git-ignored: it exists only because `prebuild` creates it, so a deploy that skips `prebuild` serves no SDK. (verified) bun 1.3.10 runs `prebuild` before `build`; whether Vercel's build runs it the same way is UNVERIFIED, so check the two URLs below after the first deploy.

Environment variables, Production (and Preview if the waitlist should work there; give Preview its own `MONGODB_DB`, never an empty one): `MONGODB_URI` (the `showbug_waitlist` URI) and `WAITLIST_IP_SALT`, from `~/secrets/showbug/prod-web.env`. Leave `MONGODB_DB` and `NEXT_PUBLIC_API_URL` unset. Paste them in the dashboard, or pipe one in from a subshell so it never touches a command line:

```sh
( set -a; . ~/secrets/showbug/prod-web.env; set +a
  printf '%s' "$WAITLIST_IP_SALT" | vercel env add WAITLIST_IP_SALT production )
```

A `.vercel/` directory at the repo root means the project was linked from the root; `vercel` commands run there. If the Git integration is connected, a push to the production branch deploys; otherwise `vercel --prod` from the repo root. After the deploy:

```sh
curl -s -o /dev/null -w '%{http_code}\n' <WEB_ORIGIN>/sdk/loader.js    # 200
curl -s -o /dev/null -w '%{http_code}\n' <WEB_ORIGIN>/sdk/session.js   # 200
curl -sI -H 'Origin: <PARTNER_ORIGIN>' <WEB_ORIGIN>/sdk/session.js | grep -i '^access-control-allow-origin'
```

The last line must print a header naming the origin or `*`. `loader.js` fetches `session.js` with a cross-origin `import()` on the first click, and nothing in the repo sets that header; whether Vercel adds it is UNVERIFIED (`docs/pilot-onboarding.md`, section 4, says what a missing header does to a partner's page). The embed snippet:

```html
<script src="<WEB_ORIGIN>/sdk/loader.js" data-key="<PUBLIC_KEY>" data-api="<API_ORIGIN>"></script>
```

The SDK files and the API must be the same generation (gate G3). Deploy both from the same commit. There is no order that avoids a gap, so do it when no partner is using the widget.

## Domains and DNS

UNVERIFIED. Suggested layout: `<your-domain>` (or `www`) to Vercel, `api.<your-domain>` to Fly.

```sh
fly certs add api.<your-domain> -a showbug-api    # prints the DNS records to create
fly certs show api.<your-domain> -a showbug-api   # repeat until the certificate is issued
```

At your DNS provider create the record Fly prints, normally a `CNAME` from `api` to `showbug-api.fly.dev`. In Vercel, Settings, Domains, add `<your-domain>` and create the records Vercel shows. Once both answer over https, use `https://api.<your-domain>` as `data-api` and in the checks above, and `<WEB_ORIGIN>` as the script host. Neither host appears in a partner's CORS settings: the API allows the origins listed per project, the bucket allows the origins in `CorsAllowedOrigins`, and neither lists your own domains.

## Backups and a restore drill

Atlas M10 and above keep cloud backups of their own (take the schedule and retention from the cluster's Backup tab; restoring one into a new cluster is done in the Atlas UI; UNVERIFIED). M0 has none. Whatever the tier, keep dumps you control: they are the only backup that does not depend on the vendor, and the only one the drill below tests.

### Back up

Back up both databases, one run each: `showbug_app` (tenant data) and `showbug` (the waitlist). The `showbug_backup` user holds the built-in `read` role on both and is the only database user here that may run `mongodump`. The URI comes from the environment; it is never put on a command line (the script hands it to `mongodump` through a mode-600 temporary file, and filters it from the output).

```sh
( set -a; . ~/secrets/showbug/prod-backup.env; set +a
  bun run backup:mongo -- --db showbug_app --keep 14
  bun run backup:mongo -- --db showbug --keep 14 )
```

(verified against a scratch replica set with these users and the real Database Tools; the same run on Atlas is UNVERIFIED) Each run writes `backups/showbug-<db>-<UTC time>.archive.gz`, for example `backups/showbug-showbug_app-20261025T220000Z.archive.gz`, and prints `ok  <path> (4.4 KiB, 12 collections, 33 documents)` when it is done. `--keep 14` then deletes all but the newest 14 archives of that database, and only if this backup succeeded. `backups/` is git-ignored and created with mode 700; set `BACKUP_DIR` to put it somewhere else. Archives hold tenant data: keep them on an encrypted disk, and copy them off the machine. `--dry-run` checks everything and writes nothing.

Caveats: a dump is not a point-in-time snapshot (it reads collections one after another while the API writes); an archive taken from `showbug_app` does not contain users or roles, which live in `admin`; schedule it yourself (a weekly `cron` or `launchd` job on a machine that is on, running the block above, is enough to start with), and look at the newest file's date now and then.

### Restore drill

A backup you have not restored is a hope. Do this before the first partner, and again after any change to the schema or the roles. There is no standing restore user: a restore needs `readWrite` on the target database, which the API, operator, migrator and backup users do not have, so an administrator creates a temporary one scoped to a drill database and deletes it afterwards.

1. In Atlas (Database Access) create `showbug_drill` with the built-in `readWrite` role on the database `showbug_restore_check` only, and a password from `openssl rand -hex 24`. Enter its URI with `showbug_uri drill.env showbug_drill`.
2. Pick an archive and check it, writing nothing:

   ```sh
   ARCHIVE=$(ls -1t backups/showbug-showbug_app-*.archive.gz | head -n 1)
   ( set -a; . ~/secrets/showbug/drill.env; set +a
     bun run restore:mongo -- "$ARCHIVE" --into showbug_restore_check --dry-run )
   ```

3. Restore into the drill database. Both `--yes` and `CONFIRM_DB` are required, and `CONFIRM_DB` must name the database that will be written:

   ```sh
   ( set -a; . ~/secrets/showbug/drill.env; set +a
     CONFIRM_DB=showbug_restore_check bun run restore:mongo -- "$ARCHIVE" --into showbug_restore_check --yes )
   ```

   A successful run prints, among other lines, `33 document(s) restored successfully. 0 document(s) failed to restore.` and reminds you to drop the copy. A restore that fails or is interrupted leaves the target partly restored; the script exits non-zero (1 on a failure, 130, 143 or 129 after INT, TERM or HUP).
4. Compare the copy with the live database: collection counts, index definitions and the schema validators, read-only on both sides, with the backup user for the source and the drill user for the copy. (`compare-restore.js` is verified on self-managed MongoDB only.)

   ```sh
   ( set -a
     . ~/secrets/showbug/prod-backup.env;  SRC_URI=$MONGODB_URI
     . ~/secrets/showbug/drill.env;        DST_URI=$MONGODB_URI
     SRC_DB=showbug_app  DST_DB=showbug_restore_check
     mongosh --nodb --quiet --file infra/mongo/compare-restore.js )
   ```

   It prints a table and ends `RESULT: showbug_restore_check matches showbug_app` (exit 0), or `RESULT: N collection(s) differ. ...` (exit 1), or exits 2 when it could not run. Counts may differ in a collection that was written to after the backup was taken; indexes and options (the validators) must not.
5. When the CLI exists, run its integrity check on the copy: in a subshell source `prod-api.env`, then `drill.env`, set `MONGODB_DB=showbug_restore_check`, and run `uv run python -m app.cli verify` from `apps/api` (UNVERIFIED). Exit 0 means the copy is consistent.
6. Write down the date, the archive's size and how many minutes steps 3 to 5 took. That is your recovery time, measured.
7. Remove the evidence: in Atlas drop the database `showbug_restore_check` (a `readWrite` user can empty it but not drop it) and delete the user `showbug_drill`; delete the `drill.env` file.

### Disaster recovery

Restoring over `showbug_app` itself needs an administrator, or a temporary `readWrite` user on `showbug_app`, for the same reason. Stop the API first (`fly machine list -a showbug-api`, then `fly machine stop <id>`; UNVERIFIED), then:

```sh
( set -a; . ~/secrets/showbug/<restore-user>.env; set +a
  CONFIRM_DB=showbug_app bun run restore:mongo -- backups/showbug-showbug_app-<stamp>.archive.gz --drop --yes )
```

`--drop` drops each collection that is in the archive before restoring it. It does not remove a collection that is not in the archive. Afterwards run `verify` and start the API. Treat everything written after the archive was taken as lost.

`restore-mongo.sh` refuses `admin`, `local` and `config` as a target, and refuses to run without `--yes` and a matching `CONFIRM_DB`. It runs `mongorestore` twice, a dry run and then the real one with `--stopOnError`, and reads the summary, because `mongorestore` itself exits 0 when nothing matched or everything was a duplicate.

## Rollback

| What | How | Note |
|---|---|---|
| API image (UNVERIFIED) | `fly releases -a showbug-api --image` lists releases with their image; `cd apps/api && fly deploy --image <ref> --ha=false` redeploys one | there is no `fly rollback` command |
| Web (UNVERIFIED) | Vercel dashboard, Deployments, a previous production deployment, Instant Rollback; or `vercel rollback` | this rolls the SDK files back with it: the API and the SDK must stay one generation (G3) |
| Database | there is no down-migration: fix forward with a new migration, or restore the last backup | an older API image runs against a newer schema only when the changes since were additive |
| Secrets (UNVERIFIED) | Fly keeps no history: put the previous values back with the `showbug_secrets` block, from the previous version of your file | `fly secrets unset NAME` removes one |
| `SECRETS_KEY` | the rotation procedure in `docs/pilot-onboarding.md`, section 8; never just replace the key | a lost or replaced key leaves sealed tracker tokens unreadable |

Write migrations so that an older image still works: add a collection, a field or an index in one release, start using it in the next, and remove the old one in a third.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `dev:all` refuses to start | a port is held or a Next dev server already runs for `apps/web`; it says which. `lsof -nP -iTCP:8000 -sTCP:LISTEN` shows who. Change `API_PORT`, `WEB_PORT` or `MONGO_PORT`, or stop the other process (the script never signals a process it did not start) |
| `dev:mongo start` exits 2 | something else holds the port: a compose `mongo`, another `mongod`. Use it, stop it, or `PORT=27018` |
| a standalone MongoDB error about transactions or replica sets | the server is not a replica set; use the one in "Run a replica set locally" |
| the host cannot find `mongo` | compose from your machine needs `directConnection=true` in the URI |
| `check:env --connect`: `ServerSelectionTimeoutError` | nothing reachable at that host: a wrong host, a firewall, or (Atlas, UNVERIFIED) your IP is not on the access list |
| `OperationFailure, code 18` | wrong user or password, or `authSource` is not `admin` |
| `not authorized on showbug_app ...` | the user's role lacks that action on that collection; a collection that `apps/api/app/db/specs.py` does not list is unusable by design |
| the Fly machine restarts in a loop | `fly logs`: a `ConfigError` names the missing variables; a restart with no Python error is an out-of-memory kill |
| a partner's Start button ends with "Something went wrong." | `session.js` cannot be imported (the header above) or the origin is not allowed: `docs/pilot-onboarding.md`, sections 2 and 4 |
| `restore-mongo.sh` refuses | its message names the reason; the header of the script lists the rules |

## Go-live checklist

For the first pilot. Each line is something you can check, not a belief.

- [ ] The decisions at the top are made and written down.
- [ ] Atlas: the cluster, three roles and the users exist; the network access is as decided.
- [ ] The AWS stack is deployed, its access key created, and every partner origin is in `CorsAllowedOrigins` (`infra/aws/README.md`).
- [ ] OpenAI: a key for this app, and a monthly spend cap.
- [ ] `~/secrets/showbug/*.env` exist with mode 600 (`ls -l`), and `git status` shows no env file.
- [ ] `bun run check:env -- --env production --env-file ... --web-env-file ... --connect` ends `0 FAIL`, and every WARN is one you can explain.
- [ ] `migrate` then `verify` ran against production (exit 0).
- [ ] The API is deployed with `--ha=false`; `fly status` shows one machine with passing checks; the G0 checks print what the pilot doc expects.
- [ ] The web app is deployed; `/sdk/loader.js` and `/sdk/session.js` answer 200, and the `Access-Control-Allow-Origin` check prints a line.
- [ ] DNS and certificates are in place for both hosts.
- [ ] Gates G0 to G4 in `docs/pilot-onboarding.md` pass. On 2026-10-25 G1 and G2 did not.
- [ ] Both databases are backed up, one restore drill has been done, and its date and duration are written down.
- [ ] You know the rollback commands above, and the previous Fly release and Vercel deployment are still there to go back to.
- [ ] Sections 3, 4 and 7 of `docs/pilot-onboarding.md` have been done once with a throwaway project.

## What was verified

| Item | Result |
|---|---|
| `scripts/dev-mongo.sh`: start, status, uri, stop, reset, refusals, on scratch ports with `mongod` 8.0.34 | (verified) |
| `scripts/dev.sh` and `scripts/setup.sh`: options, refusals, dry runs, Ctrl-C clean-up, env-file creation, skips | (verified) with stand-ins; the real `bun install`, `uv sync`, `build:sdk` and Next dev server were not run |
| `scripts/env_check.py`: every check with fake values; `--connect` against a scratch replica set (reachable, wrong password, nothing listening) | (verified) |
| `scripts/backup-mongo.sh`, `scripts/restore-mongo.sh`: against the real Database Tools 100.19.1, a scratch replica set with authentication and the least-privilege users; signals; no secret in any output | (verified) |
| `infra/mongo/gen_roles.py` and `create-users.js`: on `mongod --auth --replSet rs0`; idempotence, password changes, optional users; a privilege matrix of 67 checks for each of the 5 users with no mismatch; the real API test suite as `showbug_api` (all pass except the 5 tests that delete audit events, which that role is refused by design) and as `showbug_operator` (all pass); the real `Mongo.migrate()` as `showbug_migrator` | (verified) on self-managed MongoDB only |
| `infra/mongo/compare-restore.js`, and the whole drill in this file (backup, dry run, restore, compare) | (verified) on self-managed MongoDB only |
| `docker-compose.yml` | `docker compose config` for both profiles (verified); runtime UNVERIFIED |
| `apps/api/Dockerfile` | the build UNVERIFIED; its steps verified natively (see Deploy the API) |
| `apps/api/fly.toml` | valid TOML (verified); every Fly behaviour UNVERIFIED |
| Atlas, Fly, Vercel, AWS and OpenAI steps, the Homebrew formula names, `app.cli` | UNVERIFIED |

## See also

- `docs/pilot-onboarding.md`: the gates, allowed origins, creating an org and project, the embed snippet, key rotation, offboarding.
- `infra/aws/README.md`: the storage stack, the access key, CORS.
- `docs/tenancy.md`: the data model, the planned operator commands, sealed secrets.
- `docs/sdk-api.md`: the wire contract between the SDK and the API.
- `docs/s3-storage.md`, `docs/tickets.md`: storage and ticket sinks.
- `apps/api/fly.toml`, `apps/api/Dockerfile`, `docker-compose.yml`: the files this document explains.
- `infra/mongo/`: `gen_roles.py`, `create-users.js`, `compare-restore.js`.
