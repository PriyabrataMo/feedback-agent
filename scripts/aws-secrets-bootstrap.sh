#!/bin/bash
# Creates the Secrets Manager secrets the three environments read, and adds key NAMES that are missing.
#   AWS_PROFILE=personal3 scripts/aws-secrets-bootstrap.sh
# Safe to run again: an existing secret is never replaced and a non-empty value is never changed. MONGODB_URI
# is yours to fill (an external cluster such as Atlas). Prints names only.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${AWS_PROFILE:?set AWS_PROFILE (the personal account profile)}"
export AWS_REGION="${AWS_REGION:-ap-south-1}"
unset AWS_DEFAULT_PROFILE
umask 077; TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

# Every name exists in every secret; an empty value means "not set" (the deploy skips it).
API_KEYS="MONGODB_URI SECRETS_KEY SECRETS_KEY_PREVIOUS OPENAI_API_KEY DEV_STORAGE_SECRET DEMO_LOGIN_EMAIL DEMO_LOGIN_PASSWORD_HASH GOOGLE_CLIENT_ID DASHBOARD_BASE_URL LINEAR_OAUTH_CLIENT_ID LINEAR_OAUTH_CLIENT_SECRET GITHUB_APP_ID GITHUB_APP_SLUG GITHUB_APP_PRIVATE_KEY GITHUB_APP_CLIENT_ID GITHUB_APP_CLIENT_SECRET GITHUB_APP_WEBHOOK_SECRET WORKER_CONCURRENCY EMAIL_PROVIDER EMAIL_FROM EMAIL_REPLY_TO WAITLIST_IP_SALT WAITLIST_DB WAITLIST_ALLOWED_ORIGINS ORG_DAILY_SESSIONS PLATFORM_DAILY_SESSIONS RETENTION_DAYS PLAYBACK_DIRECT FINALIZE_DROP_SOURCES LIFECYCLE LOG_LEVEL"
# LINEAR_API_KEY, LINEAR_TEAM_ID and TICKET_WEBHOOK_* are no longer added. Values already in a secret stay until
# `python -m app.cli import-env-destination <org> <project>` has moved them to a project (docs/integrations.md).
# The web holds no database credentials: the landing page's waitlist form posts to the API (docs/deploy.md, "Waitlist").
# MONGODB_URI and WAITLIST_IP_SALT in an existing web secret are left alone (a value is never removed here): delete them
# once the API serves the waitlist. WAITLIST_DB and WAITLIST_ALLOWED_ORIGINS stay empty to take the deploy's per-env default.
WEB_KEYS="GOOGLE_CLIENT_ID GOOGLE_CLIENT_SECRET APP_URL"

sm() { aws secretsmanager "$@"; }
exists() { sm describe-secret --secret-id "$1" >/dev/null 2>&1; }
load() { sm get-secret-value --secret-id "$1" --query SecretString --output text; }
save() {  # id: create it, or store a new version when $TMP/new.json differs from $TMP/cur.json
  if ! exists "$1"; then
    sm create-secret --name "$1" --secret-string "file://$TMP/new.json" --tags Key=app,Value=showbug >/dev/null
    echo "created $1"
  elif ! cmp -s <(jq -S . "$TMP/cur.json") <(jq -S . "$TMP/new.json"); then
    sm put-secret-value --secret-id "$1" --secret-string "file://$TMP/new.json" >/dev/null
    echo "updated $1: $(jq -rn --slurpfile a "$TMP/cur.json" --slurpfile b "$TMP/new.json" \
      '[$b[0] | to_entries[] | select($a[0][.key] != .value) | .key] | join(" ")')"
  fi
}

for env in dev preprod prod; do
  for kind in api web; do
    id="showbug/$env/$kind"
    if exists "$id"; then load "$id" > "$TMP/cur.json"
    elif [ "$env" != dev ]; then load "showbug/dev/$kind" > "$TMP/cur.json"  # a copy of dev
    elif [ "$kind" = api ] && exists showbug/prod/api; then load showbug/prod/api > "$TMP/cur.json"  # today's values
    else echo '{}' > "$TMP/cur.json"; fi
    KEYS=$([ "$kind" = api ] && echo "$API_KEYS" || echo "$WEB_KEYS") \
    RANDOM_HEX=$(openssl rand -hex 32) FERNET=$(openssl rand -base64 32 | tr '+/' '-_') \
    jq --arg kind "$kind" '
      reduce (env.KEYS | split(" "))[] as $k (.; .[$k] //= "")
      | if $kind == "api" and .WAITLIST_IP_SALT == "" then .WAITLIST_IP_SALT = env.RANDOM_HEX else . end
      | if $kind == "api" and .DEV_STORAGE_SECRET == "" then .DEV_STORAGE_SECRET = env.RANDOM_HEX else . end
      | if $kind == "api" and .EMAIL_PROVIDER == "" then .EMAIL_PROVIDER = "ses" else . end
      | if $kind == "api" and .EMAIL_FROM == "" then .EMAIL_FROM = "Showbug <noreply@showbugai.com>" else . end
      | if $kind == "api" and .SECRETS_KEY == "" then .SECRETS_KEY = env.FERNET else . end' "$TMP/cur.json" > "$TMP/new.json"
    save "$id"
  done
done

# The demo sign-in. When dev has none, one random password is made for every environment that has none.
# Only its hash goes to the API; the password itself goes to showbug/demo-login, which the machine cannot read.
if [ -z "$(load showbug/dev/api | jq -r .DEMO_LOGIN_PASSWORD_HASH)" ]; then
  export DEMO_EMAIL="${DEMO_LOGIN_EMAIL:-demo@showbugai.com}" DEMO_PW; DEMO_PW=$(openssl rand -hex 12)
  export DEMO_HASH; DEMO_HASH=$(cd apps/api && uv run -q python -c \
    'import os; from app.tenancy.passwords import _hash_sync; print(_hash_sync(os.environ["DEMO_PW"]))')
  for env in dev preprod prod; do
    load "showbug/$env/api" > "$TMP/cur.json"
    jq 'if .DEMO_LOGIN_PASSWORD_HASH == "" then .DEMO_LOGIN_EMAIL = env.DEMO_EMAIL | .DEMO_LOGIN_PASSWORD_HASH = env.DEMO_HASH else . end' \
      "$TMP/cur.json" > "$TMP/new.json"
    save "showbug/$env/api"
  done
  exists showbug/demo-login && load showbug/demo-login > "$TMP/cur.json"
  jq -n '{email: env.DEMO_EMAIL, password: env.DEMO_PW}' > "$TMP/new.json"
  save showbug/demo-login
  echo "demo password: aws secretsmanager get-secret-value --secret-id showbug/demo-login --query SecretString --output text"
fi
echo "done"
