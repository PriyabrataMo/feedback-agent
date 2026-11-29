#!/bin/bash
# Runs ON the EC2 machine (as root, through SSM) from the unpacked bundle: deploy.sh <env> <bucket> <base> [web|noweb]
# Deploys ONE build to ONE environment and leaves the others running. Safe to run again. Prints names and statuses,
# never a secret value.
#
# The bundle is this directory, from main at deploy time (docs/releasing.md): the deploy machinery only, never app code.
# Which build to run comes in server/build.env (BUILD=<number>, COMPONENTS=both|api|web), written by
# scripts/deploy-api-aws.sh. The SSM document showbug-deploy takes only Env and Web, so the file is how a build number
# reaches the box without changing it. The images come from the build: s3://<bucket>/builds/<N>/{api,web}.tar.gz,
# checked against builds/<N>/manifest.json and `docker load`ed. The box never builds.
#
# The components not in COMPONENTS keep their image and are restarted on it, so they read the new env file.
#
# The new version is loaded, migrated for and started NEXT TO the running one (api-<env>-new, worker-<env>-new,
# web-<env>-new) and takes over only when every new container answers. If one never does, nothing that runs has been
# touched. If something fails after the takeover, the previous images are started again under the canonical names.
# Either way the script exits non-zero. Images, per component (the web the same):
#   showbug-api:<env>        the live version         showbug-api:<env>-new    the candidate, until it has taken over
#   showbug-api:<env>-prev   the version before it, kept so that a rollback needs nothing from the bucket
set -euo pipefail

ENV="$1" BUCKET="$2" BASE="$3" WEB="${4:-web}"
REGION="${AWS_REGION:-ap-south-1}" DOMAIN=showbugai.com
case "$ENV" in
  dev)     APP_ENV=dev        DB=showbug_dev     WAITLIST_DB=showbug_waitlist_dev     API_HOST="dev-api.$DOMAIN"     WEB_HOST="dev.$DOMAIN" ;;
  preprod) APP_ENV=preprod    DB=showbug_preprod WAITLIST_DB=showbug_waitlist_preprod API_HOST="preprod-api.$DOMAIN" WEB_HOST="preprod.$DOMAIN" ;;
  prod)    APP_ENV=production DB=showbug_app     WAITLIST_DB=showbug                  API_HOST="api.$DOMAIN"         WEB_HOST="app.$DOMAIN" ;;
  *) echo "unknown environment: $ENV" >&2; exit 2 ;;
esac
SRC="$(cd "$(dirname "$0")/.." && pwd)"   # the unpacked bundle: server/
ETC="/etc/showbug/$ENV" NET="showbug-$ENV"

# --- which build: server/build.env, checked before anything is touched -----------------------------------
BUILD="" COMPONENTS=""
[ -f "$SRC/server/build.env" ] || { echo "server/build.env is missing: the bundle does not say which build to deploy" >&2; exit 2; }
while IFS='=' read -r key value; do   # read, never sourced: only these two names, only these values
  case "$key" in BUILD) BUILD="$value" ;; COMPONENTS) COMPONENTS="$value" ;; esac
done < "$SRC/server/build.env"
[[ "$BUILD" =~ ^[1-9][0-9]*$ ]] || { echo "server/build.env: BUILD must be a build number, got '$BUILD'" >&2; exit 2; }
case "$COMPONENTS" in both|api|web) ;; *) echo "server/build.env: COMPONENTS must be both, api or web, got '$COMPONENTS'" >&2; exit 2 ;; esac
# Web=noweb is what the document is sent with for an API-only deploy: anything else that says so is a mismatch.
if [ "$WEB" = noweb ] && [ "$COMPONENTS" != api ]; then echo "Web=noweb but COMPONENTS=$COMPONENTS" >&2; exit 2; fi
NEW_API=no NEW_WEB=no
[ "$COMPONENTS" = web ] || NEW_API=yes
[ "$COMPONENTS" = api ] || NEW_WEB=yes
umask 077
install -d -m 700 "$ETC" /etc/showbug/caddy
# Two deploys of one environment at once would remove each other's new containers.
exec 9>"$ETC/deploy.lock"
flock -n 9 || { echo "another deploy of $ENV is running" >&2; exit 1; }
# Downloads go to disk, not /tmp: /tmp is a tmpfs on Amazon Linux 2023 and the tarballs are hundreds of MB.
INCOMING="/var/lib/showbug/$ENV/incoming"
rm -rf "$INCOMING"
install -d -m 700 "$INCOMING"
trap 'rm -rf "$INCOMING"' EXIT   # until on_exit takes over, which removes it too
docker network inspect showbug >/dev/null 2>&1 || docker network create showbug >/dev/null
docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null

# --- env files: the secret's non-empty values, then what is fixed per environment ---------------------
secret_env() {  # secret id, names the secret may not set
  aws secretsmanager get-secret-value --region "$REGION" --secret-id "$1" --query SecretString --output text \
    | jq -r --arg fixed "$2" 'to_entries[] | select(.value != "" and (.key | IN($fixed | split(" ")[]) | not)) | "\(.key)=\(.value)"'
}
default() { grep -q "^$2=" "$1" || echo "$2=$3" >> "$1"; }   # file, name, value used when the secret has none

secret_env "showbug/$ENV/api" "APP_ENV MONGODB_DB STORAGE_BACKEND S3_BUCKET S3_REGION S3_KEY_PREFIX DATA_DIR DELIVERY_WORKER" > "$ETC/api.env"
cat >> "$ETC/api.env" <<VARS
APP_ENV=$APP_ENV
MONGODB_DB=$DB
STORAGE_BACKEND=s3
S3_BUCKET=$BUCKET
S3_REGION=$REGION
S3_KEY_PREFIX=showbug/$ENV
AWS_DEFAULT_REGION=$REGION
DATA_DIR=/data
FORWARDED_ALLOW_IPS=*
DELIVERY_WORKER=off
VARS
default "$ETC/api.env" DASHBOARD_BASE_URL "https://$WEB_HOST"

secret_env "showbug/$ENV/web" "MONGODB_DB SHOWBUG_API_URL NODE_ENV" > "$ETC/web.env"
cat >> "$ETC/web.env" <<VARS
MONGODB_DB=$WAITLIST_DB
SHOWBUG_API_URL=http://api-$ENV:8000
VARS
# The public URLs: the web image bakes in none (one image serves every environment), the server reads these at run time.
default "$ETC/web.env" APP_URL "https://$WEB_HOST"
default "$ETC/web.env" SITE_URL "https://$WEB_HOST"
default "$ETC/web.env" PUBLIC_API_URL "https://$API_HOST"

# --- MongoDB: an external cluster (e.g. Atlas). Each env's secrets carry its MONGODB_URI. -------------
for f in "$ETC/api.env" "$ETC/web.env"; do
  grep -q '^MONGODB_URI=mongodb' "$f" || { echo "MONGODB_URI missing in showbug/$ENV secrets" >&2; exit 1; }
done

# --- the build: its manifest says it exists and what it holds -------------------------------------------
# A build without manifest.json does not exist: it is uploaded last, so a build cut short has none.
MANIFEST="$INCOMING/manifest.json"
aws s3 cp --only-show-errors "s3://$BUCKET/builds/$BUILD/manifest.json" "$MANIFEST" \
  || { echo "build $BUILD does not exist (no builds/$BUILD/manifest.json)" >&2; exit 1; }
[ "$(jq -r '.build' "$MANIFEST")" = "$BUILD" ] || { echo "builds/$BUILD/manifest.json names another build" >&2; exit 1; }
# The workflow refuses this too. The box checks again because it is the last thing between a branch and prod.
if [ "$ENV" != dev ] && [ "$(jq -r 'if has("is_branch_build") then .is_branch_build else .branch != "main" end' "$MANIFEST")" != false ]; then
  echo "build $BUILD is a branch build ($(jq -r '.branch // "unknown branch"' "$MANIFEST")): only dev may run it" >&2
  exit 1
fi
echo "build $BUILD: $(jq -r '"\(.commit // "?" | .[0:12]) \(.branch // "?")"' "$MANIFEST"), components: $COMPONENTS"

# What an earlier deploy left behind. This comes after the checks above, which must not change anything that runs. A deploy
# killed between the two renames of its takeover (SSM timeout, lost connection) left the old container without its name:
# it gets the name back first, so this deploy starts from a serving environment. New and set-aside containers go, and so
# do the failed ones that were kept for `docker logs`.
for c in api worker web; do
  if ! docker container inspect "$c-$ENV" >/dev/null 2>&1 && docker container inspect "$c-$ENV-old" >/dev/null 2>&1; then
    docker rename "$c-$ENV-old" "$c-$ENV"
  fi
  docker rm -f "$c-$ENV-new" "$c-$ENV-old" "$c-$ENV-failed" >/dev/null 2>&1 || true
done

# --- what each container must answer, and how every container is started -------------------------------
# The worker touches its heartbeat file on every claim loop; stale for 3 minutes means stuck. SIGTERM drains it.
WORKER_ALIVE='import os,sys,time; sys.exit(0 if time.time() - os.path.getmtime("/tmp/showbug-worker.alive") < 180 else 1)'
# /readyz asks MongoDB (/healthz does not): an API that cannot reach its database is not ready to take over.
API_READY='import json,sys,urllib.request; r = urllib.request.urlopen("http://127.0.0.1:8000/readyz", timeout=3); sys.exit(0 if r.status == 200 and json.load(r).get("ok") is True else 1)'
WEB_READY='fetch("http://127.0.0.1:3000/login").then(r=>process.exit(r.ok?0:1),()=>process.exit(1))'
# Docker's json-file logs grow without a limit by default, and the daemon's default is not in the repo (there is no
# server bootstrap), so every long-running container below rotates its own: three files of 10 MB at most.
LOG_SIZE=10m
LOG_OPTS=(--log-driver json-file --log-opt "max-size=$LOG_SIZE" --log-opt max-file=3)

# The same three starts serve the new containers and a rollback: container name, image.
# The instance role supplies the S3 credentials (metadata hop limit 2 lets a container reach it).
run_api() {
  docker run -d "${LOG_OPTS[@]}" --name "$1" --restart always --network "$NET" --memory 400m --env-file "$ETC/api.env" \
    -v "/var/lib/showbug/$ENV/data:/data" "$2" >/dev/null
}
# The delivery worker: same image and env file as the API; sends tickets and webhooks (docs/integrations.md).
run_worker() {
  docker run -d "${LOG_OPTS[@]}" --name "$1" --restart always --network "$NET" --memory 300m --env-file "$ETC/api.env" \
    --stop-timeout 30 --health-cmd "python -c '$WORKER_ALIVE'" --health-interval 30s --health-retries 3 \
    -v "/var/lib/showbug/$ENV/data:/data" "$2" python -m app.worker >/dev/null
}
run_web() {
  docker run -d "${LOG_OPTS[@]}" --name "$1" --restart always --network "$NET" --memory 300m --env-file "$ETC/web.env" "$2" >/dev/null
}

healthy() {  # "container" or "container:what it checks", then a command that exits 0 when it answers
  local name="${1%%:*}" _
  for _ in $(seq 1 30); do
    if docker exec "$name" "${@:2}" 2>/dev/null; then echo "$1: healthy"; return 0; fi
    sleep 2
  done
  # A status line only. This output ends up in a public Actions log, and container logs can hold anything a request
  # carried, so they stay on the box: `docker logs --tail 40 <name>` over SSM. A new container that fails is kept,
  # stopped, as <component>-<env>-failed (see `keep`), so that there is a log to read.
  echo "$1: NOT healthy ($(docker inspect "$name" --format 'state={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} exit={{.State.ExitCode}} restarts={{.RestartCount}}' 2>/dev/null || echo 'container not found'))"
  return 1
}
verify() {  # name suffix: -new for the new containers, none for the live ones
  healthy "api-$ENV$1" python -c "$API_READY"
  healthy "worker-$ENV$1" python -c "$WORKER_ALIVE"
  [ -z "$WEB_CAND" ] || healthy "web-$ENV$1" node -e "$WEB_READY"
}

# One image of the build (api or web): downloaded, checked against the manifest's sha256, loaded, and
# tagged as the candidate. The build's own tag (showbug-api:build-<N>, say) goes again: a tag keeps an image from ever
# being pruned, and the -new, live and -prev tags are the only ones this script looks after.
load_build() {  # component, candidate tag
  local file="$INCOMING/$1.tar.gz" want got out ref
  aws s3 cp --only-show-errors "s3://$BUCKET/builds/$BUILD/$1.tar.gz" "$file"
  # Required: a re-run of a build may replace its tarballs, but nothing may replace its manifest (S3 refuses a second
  # write), so the manifest's checksum is what stops another build's upload from passing for this one.
  want="$(jq -r --arg c "$1" '.sha256[$c] // empty' "$MANIFEST")"
  [ -n "$want" ] || { echo "builds/$BUILD/manifest.json has no sha256 for $1" >&2; return 1; }
  got="$(sha256sum "$file" | cut -d' ' -f1)"
  [ "$got" = "$want" ] || { echo "builds/$BUILD/$1.tar.gz does not match its manifest (sha256)" >&2; return 1; }
  out="$(gunzip -c "$file" | docker load)"
  rm -f "$file"
  ref="$(sed -n 's/^Loaded image: //p' <<< "$out" | tail -n 1)"
  [ -n "$ref" ] || ref="$(sed -n 's/^Loaded image ID: //p' <<< "$out" | tail -n 1)"
  [ -n "$ref" ] || { echo "builds/$BUILD/$1.tar.gz: docker load named no image" >&2; return 1; }
  docker tag "$ref" "$2"
  case "$ref" in sha256:*) ;; "$2") ;; *) docker rmi "$ref" >/dev/null ;; esac
}

image_of() { docker container inspect --format '{{.Image}}' "$1" 2>/dev/null || true; }   # empty: no such container
keep() {  # component, container: a new container that failed is stopped, never restarted by Docker, and kept as <component>-<env>-failed
  docker container inspect "$2" >/dev/null 2>&1 || return 0
  docker update --restart no "$2" >/dev/null 2>&1 || true   # `always` would start it again whenever the Docker daemon starts
  docker stop -t 5 "$2" >/dev/null 2>&1 || true
  docker rename "$2" "$1-$ENV-failed" >/dev/null 2>&1 || true
}
swap() {  # component: its new container takes the name Caddy knows, and the one it replaces is set aside
  if docker container inspect "$1-$ENV" >/dev/null 2>&1; then docker rename "$1-$ENV" "$1-$ENV-old"; fi
  docker rename "$1-$ENV-new" "$1-$ENV"
}
promote() {  # live tag, candidate tag, image that ran before: the candidate goes live and the one it replaced becomes -prev
  local new
  new="$(docker image inspect --format '{{.Id}}' "$2")"
  if [ -n "$3" ] && [ "$3" != "$new" ]; then docker tag "$3" "$1-prev"; fi   # an unchanged image must not push the real previous one out
  docker tag "$2" "$1"
  docker rmi "$2" >/dev/null
}

# What went wrong is undone by the state the script was in. Before the takeover nothing that runs was touched, so the
# new containers are only set aside. After it, the previous image is started again for every component. The failed
# containers stay (stopped) until the next deploy, for an operator to read with `docker logs` over SSM.
discard() {
  local c
  echo "$ENV: not deployed; what was running is untouched. The new containers wait, stopped, as *-$ENV-failed until the next deploy" >&2
  for c in api worker web; do keep "$c" "$c-$ENV-new"; done
  # A kept container still uses its image, and Docker will not untag the last name of an image that is in use: then the
  # tag stays until the next build moves it. With no container (a failed migration, say) it goes.
  docker rmi "$API_NEW" "$WEB_NEW" >/dev/null 2>&1 || true
}
roll_back() {
  local c img n
  echo "$ENV: the new version failed after taking over; starting the previous one again" >&2
  for c in "${PARTS[@]}"; do
    img="$API_OLD"; [ "$c" != web ] || img="$WEB_OLD"
    if [ -z "$img" ]; then echo "$c: no previous version to go back to" >&2; continue; fi   # a first deploy
    for n in "$c-$ENV-new" "$c-$ENV-old" "$c-$ENV"; do   # whichever is left: the previous version's goes, the new one's is kept
      if [ "$(image_of "$n")" = "$img" ]; then docker rm -f "$n" >/dev/null 2>&1 || true; else keep "$c" "$n"; fi
    done
    "run_$c" "$c-$ENV" "$img"
  done
  verify "" || true
  echo "$ENV: rolled back to the previous version. The failed containers wait, stopped, as *-$ENV-failed until the next deploy" >&2
}
on_exit() {
  local rc=$?
  trap - EXIT
  set +e
  rm -rf "$INCOMING"
  if [ "$rc" -ne 0 ]; then
    case "$STAGE" in
      before) discard ;;
      after) roll_back ;;
    esac
  fi
  exit "$rc"
}

# --- the new version: loaded, migrated for and started next to the old one ------------------------------
API_IMG="showbug-api:$ENV" API_NEW="showbug-api:$ENV-new" WEB_IMG="showbug-web:$ENV" WEB_NEW="showbug-web:$ENV-new"
# What runs now, from the containers themselves (a tag can lag behind them); empty on a first deploy.
API_OLD="$(image_of "api-$ENV")" WEB_OLD="$(image_of "web-$ENV")"
API_CAND="" WEB_CAND="" PARTS=(api worker) STAGE=before   # the images to start; what this deploy replaces; where it is
trap on_exit EXIT
trap 'exit 143' INT TERM HUP   # a killed deploy still goes through on_exit

# The candidate of a component in this build is its image from the bucket. One that is not stays on its live image.
if [ "$NEW_API" = yes ]; then
  load_build api "$API_NEW"
  API_CAND="$API_NEW"
elif docker image inspect "$API_IMG" >/dev/null 2>&1; then
  API_CAND="$API_IMG"
else
  echo "no API image in $ENV yet, so a web-only deploy has nothing to serve it: deploy both components" >&2
  exit 1
fi
if [ "$NEW_WEB" = yes ]; then
  load_build web "$WEB_NEW"
  WEB_CAND="$WEB_NEW"
elif docker image inspect "$WEB_IMG" >/dev/null 2>&1; then
  WEB_CAND="$WEB_IMG"   # API only: the same image, the new env file
fi
[ -z "$WEB_CAND" ] || PARTS+=(web)

# Migrations run with the NEW image while the old version still serves, so they must be expand-then-contract: the
# version that runs now (and the one a rollback brings back) has to keep working on the schema they leave. Add and
# backfill in one build; tighten or remove in a later one (docs/releasing.md). Back up first when one is not additive.
# A deploy that keeps the API on its image has nothing new to migrate.
[ "$API_CAND" != "$API_NEW" ] || docker run --rm --network "$NET" --env-file "$ETC/api.env" "$API_NEW" python -c '
import asyncio, os
from app.db.client import Mongo
async def main():
    mongo = await Mongo.connect(os.environ["MONGODB_URI"], os.environ["MONGODB_DB"])
    try:
        print("migrations applied:", await mongo.migrate())
    finally:
        await mongo.close()
asyncio.run(main())'

install -d -o 10001 -g 10001 "/var/lib/showbug/$ENV/data"   # the image runs as uid 10001
run_api "api-$ENV-new" "$API_CAND"
run_worker "worker-$ENV-new" "$API_CAND"   # briefly two workers: claims are atomic and leased, so that is safe
[ -z "$WEB_CAND" ] || run_web "web-$ENV-new" "$WEB_CAND"
verify -new   # a failure here ends the script, and on_exit sets the new containers aside

# --- the takeover --------------------------------------------------------------------------------------
# Caddy finds a container by its name, and Docker's DNS follows a rename at once. Residual risk, a few moments: between
# the two renames (about 0.1 s) the name resolves to nothing, so a request that needs a new connection to that
# upstream right then gets a 502; and a request on a keep-alive connection that the old container closes while it
# drains (docker stop waits up to 30 s for requests in flight) may need one retry from its client.
STAGE=after
[ "$ENV" != prod ] || docker rm -f api >/dev/null 2>&1 || true   # the container from before there were environments
OLDS=()
for c in "${PARTS[@]}"; do swap "$c"; OLDS+=("$c-$ENV-old"); done
docker stop -t 30 "${OLDS[@]}" >/dev/null 2>&1 || true   # one call: they stop together; a missing one (first deploy) is no error
docker rm -f "${OLDS[@]}" >/dev/null 2>&1 || true

# --- Caddy: one container for every environment; a deploy reloads it ---------------------------------
cp "$SRC/server/Caddyfile" /etc/showbug/caddy/Caddyfile
# Also replaced once if it predates log rotation, so Caddy's own log gets the limit too.
if [ "$(docker inspect caddy --format '{{index .Config.Labels "base"}}' 2>/dev/null)" != "$BASE" ] \
  || [ "$(docker inspect caddy --format '{{index .HostConfig.LogConfig.Config "max-size"}}' 2>/dev/null)" != "$LOG_SIZE" ]; then
  docker rm -f caddy >/dev/null 2>&1 || true
  docker run -d "${LOG_OPTS[@]}" --name caddy --restart always --network "$NET" --label "base=$BASE" -e "BASE=$BASE" \
    -p 80:80 -p 443:443 -p 443:443/udp -v /etc/showbug/caddy:/etc/caddy:ro -v /var/lib/showbug/caddy:/data \
    caddy:2-alpine >/dev/null
  RELOAD=no   # it started with the file above
else
  RELOAD=yes
fi
# A new container is on this environment's network only, and one proxy serves them all: join every network there is.
for env in dev preprod prod; do
  if docker network inspect "showbug-$env" >/dev/null 2>&1; then docker network connect "showbug-$env" caddy 2>/dev/null || true; fi
done
if [ "$RELOAD" = yes ]; then
  docker exec caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 \
    || { echo "caddy: reload failed; the running proxy keeps its old configuration (docker logs caddy, on the box)" >&2; exit 1; }
fi

# --- health of what now serves: each container, and Caddy's way to it --------------------------------
verify ""
healthy "caddy:api-$ENV" wget -q -T 3 -O /dev/null "http://api-$ENV:8000/readyz"   # by the name Caddy uses, from its side
[ -z "$WEB_CAND" ] || healthy "caddy:web-$ENV" wget -q -T 3 -O /dev/null "http://web-$ENV:3000/login"

STAGE=finished
[ "$API_CAND" != "$API_NEW" ] || promote "$API_IMG" "$API_NEW" "$API_OLD"
[ "$WEB_CAND" != "$WEB_NEW" ] || promote "$WEB_IMG" "$WEB_NEW" "$WEB_OLD"
docker image prune -f >/dev/null   # dangling images only: the -prev tags keep their images
echo "build $BUILD ($COMPONENTS) serves $ENV. api: https://$API_HOST  web: https://$WEB_HOST"
