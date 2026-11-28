#!/usr/bin/env bash
# Local development = the dev environment. Runs the API and the web app natively (no Docker) with the dev
# secrets, the dev database (showbug_dev on Atlas) and the dev S3 prefix. What you create locally is real
# dev data: prefix test names with "qa-".
#
#   scripts/dev-local.sh pull      write apps/api/.env.dev-local and apps/web/.env.dev-local (mode 600)
#   scripts/dev-local.sh status    read-only: which migrations of THIS working tree dev has not applied
#   scripts/dev-local.sh up        pull if needed, then start api + web (Ctrl-C stops them). No worker.
#   scripts/dev-local.sh api|web   start one of them in the foreground
#   scripts/dev-local.sh worker    start the delivery worker, on purpose only: it warns (see below)
#
# Environment (optional): API_PORT (8000), WEB_PORT (3000), SHOWBUG_AWS_PROFILE (personal3), SHOWBUG_AWS_REGION (ap-south-1).
#
# The worker is never part of `up`. Dev's deployed worker and a local one claim from the same delivery queue,
# in dev's database, so a local worker takes dev's webhook and ticket deliveries and sends them with your
# unmerged code (a ticket can then link to localhost). Start `worker` only to test worker code, and stop it
# when you are done.
#
# Safety:
# - Never prints a secret value. The env files are gitignored (checked before writing).
# - APP_ENV=dev, as on the dev box: the API never migrates by itself and REFUSES TO START while this
#   tree has migrations dev lacks. Do not "fix" that by running `python -m app.cli migrate` from a
#   branch: a migration reaches dev through a deploy. `status` shows what is pending.
# - The web app gets no MONGODB_URI, so the local waitlist form fails instead of writing to the
#   shared showbug_waitlist_* databases.
# - Google sign-in does not work on localhost (the redirect is not registered): use the demo sign-in.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
API_ENV="$REPO/apps/api/.env.dev-local"
WEB_ENV="$REPO/apps/web/.env.dev-local"
API_PORT="${API_PORT:-8000}" WEB_PORT="${WEB_PORT:-3000}"
# Not taken from AWS_PROFILE: a shell that already carries another profile (an SSO one, say) would break S3.
# boto3 reads AWS_DEFAULT_PROFILE before AWS_PROFILE, so that one is cleared too.
unset AWS_DEFAULT_PROFILE
export AWS_PROFILE="${SHOWBUG_AWS_PROFILE:-personal3}" AWS_REGION="${SHOWBUG_AWS_REGION:-ap-south-1}"
export AWS_DEFAULT_REGION="$AWS_REGION"

pull() {
  for f in "$API_ENV" "$WEB_ENV"; do
    git -C "$REPO" check-ignore -q "$f" || { echo "refusing: $f is not gitignored" >&2; exit 1; }
  done
  local bucket
  bucket="$(aws cloudformation describe-stacks --stack-name showbug-storage \
    --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)"
  [ -n "$bucket" ] && [ "$bucket" != None ] || { echo "could not read the storage bucket name" >&2; exit 1; }
  umask 077
  # The secret's non-empty values, shell-quoted, minus what is fixed locally; then the local overrides.
  secret() {  # secret id, space-separated names to leave out
    aws secretsmanager get-secret-value --secret-id "$1" --query SecretString --output text \
      | SKIP="$2" python3 -c '
import json, os, shlex, sys
skip = set(os.environ["SKIP"].split())
for k, v in json.load(sys.stdin).items():
    if v != "" and k not in skip:
        print(f"{k}={shlex.quote(str(v))}")'
  }
  {
    secret showbug/dev/api "APP_ENV MONGODB_DB STORAGE_BACKEND S3_BUCKET S3_REGION S3_KEY_PREFIX DATA_DIR DELIVERY_WORKER DASHBOARD_BASE_URL"
    cat <<VARS
APP_ENV=dev
MONGODB_DB=showbug_dev
STORAGE_BACKEND=s3
S3_BUCKET=$bucket
S3_REGION=$AWS_REGION
S3_KEY_PREFIX=showbug/dev
DELIVERY_WORKER=off
DASHBOARD_BASE_URL=http://localhost:$WEB_PORT
VARS
  } >"$API_ENV"
  {
    secret showbug/dev/web "MONGODB_URI MONGODB_DB SHOWBUG_API_URL NODE_ENV APP_URL PUBLIC_API_URL NEXT_PUBLIC_API_URL GOOGLE_CLIENT_ID GOOGLE_CLIENT_SECRET"
    cat <<VARS
SHOWBUG_API_URL=http://127.0.0.1:$API_PORT
PUBLIC_API_URL=http://localhost:$API_PORT
NEXT_PUBLIC_API_URL=http://localhost:$API_PORT
APP_URL=http://localhost:$WEB_PORT
VARS
  } >"$WEB_ENV"
  chmod 600 "$API_ENV" "$WEB_ENV"
  echo "wrote $(wc -l <"$API_ENV" | tr -d ' ') names to apps/api/.env.dev-local and $(wc -l <"$WEB_ENV" | tr -d ' ') to apps/web/.env.dev-local"
}

load() { [ -f "$1" ] || pull; set -a; . "$1"; set +a; }

status() {
  load "$API_ENV"
  (cd "$REPO/apps/api" && uv run python -c '
import asyncio, os
from app.db.client import Mongo
async def main():
    mongo = await Mongo.connect(os.environ["MONGODB_URI"], os.environ["MONGODB_DB"])
    try:
        for version, state in await mongo.migration_status():
            print(f"{state:9} {version}")
    finally:
        await mongo.close()
asyncio.run(main())')
}

api() { load "$API_ENV"; cd "$REPO/apps/api"; exec uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port "$API_PORT"; }
worker() {
  echo "warning: this worker competes with dev's own delivery worker: it takes dev's deliveries and sends them with your unmerged code" >&2
  load "$API_ENV"; cd "$REPO/apps/api"; exec uv run python -m app.worker
}
web() { load "$WEB_ENV"; cd "$REPO/apps/web"; exec bun run dev -- -p "$WEB_PORT"; }

case "${1:-up}" in
  pull) pull ;;
  status) status ;;
  api) api ;;
  worker) worker ;;
  web) web ;;
  up)
    [ -f "$API_ENV" ] && [ -f "$WEB_ENV" ] || pull
    # No worker: dev's own serves the shared queue (see the header). `worker` starts one on purpose.
    trap 'kill 0' EXIT INT TERM
    "$0" api & "$0" web &
    wait
    ;;
  *) sed -n '2,10p' "$0"; exit 2 ;;
esac
