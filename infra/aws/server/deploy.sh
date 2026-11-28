#!/bin/bash
# Runs ON the EC2 machine (as root, through SSM) from the unpacked bundle: deploy.sh <env> <bucket> <base> <web|noweb>
# Deploys ONE environment and leaves the others running. Safe to run again. Prints names and statuses,
# never a secret value.
#
# The new version is built, migrated for and started NEXT TO the running one (api-<env>-new, worker-<env>-new,
# web-<env>-new) and takes over only when every new container answers. If one never does, nothing that runs has been
# touched. If something fails after the takeover, the previous images are started again under the canonical names.
# Either way the script exits non-zero. Images, per component (the web the same):
#   showbug-api:<env>        the live version         showbug-api:<env>-new    the candidate, until it has taken over
#   showbug-api:<env>-prev   the version before it, kept so that a rollback never rebuilds from source
set -euo pipefail

ENV="$1" BUCKET="$2" BASE="$3" WEB="${4:-web}"
REGION="${AWS_REGION:-ap-south-1}" DOMAIN=showbugai.com
case "$ENV" in
  dev)     APP_ENV=dev        DB=showbug_dev     WAITLIST_DB=showbug_waitlist_dev     API_HOST="dev-api.$DOMAIN"     WEB_HOST="dev.$DOMAIN" ;;
  preprod) APP_ENV=preprod    DB=showbug_preprod WAITLIST_DB=showbug_waitlist_preprod API_HOST="preprod-api.$DOMAIN" WEB_HOST="preprod.$DOMAIN" ;;
  prod)    APP_ENV=production DB=showbug_app     WAITLIST_DB=showbug                  API_HOST="api.$DOMAIN"         WEB_HOST="app.$DOMAIN" ;;
  *) echo "unknown environment: $ENV" >&2; exit 2 ;;
esac
# Pages whose browsers may call POST /api/v1/waitlist (the landing page's form): showbugai.com for prod, and each
# environment's own web host (its showbugai.com name and the machine's sslip.io name). Localhost only in dev.
case "$ENV" in
  dev)     WAITLIST_ORIGINS="https://$WEB_HOST,https://dev.$BASE,http://localhost:3000,http://localhost:3001" ;;
  preprod) WAITLIST_ORIGINS="https://$WEB_HOST,https://preprod.$BASE" ;;
  prod)    WAITLIST_ORIGINS="https://$DOMAIN,https://www.$DOMAIN,https://$WEB_HOST,https://app.$BASE" ;;
esac
SRC="$(cd "$(dirname "$0")/.." && pwd)"   # the unpacked bundle: api/ and server/
ETC="/etc/showbug/$ENV" NET="showbug-$ENV"
umask 077
install -d -m 700 "$ETC" /etc/showbug/caddy
# Two deploys of one environment at once would remove each other's new containers.
exec 9>"$ETC/deploy.lock"
flock -n 9 || { echo "another deploy of $ENV is running" >&2; exit 1; }
docker network inspect showbug >/dev/null 2>&1 || docker network create showbug >/dev/null
docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null

# --- Caddy, prepared first: a failure here changes nothing that is running ----------------------------
# Stock Caddy cannot limit requests per client address, so the image is built from caddy.Dockerfile, once per
# version of that file (the tag is its hash). The build takes several minutes and peaked at about 200 MB of memory
# when measured. The new Caddyfile is checked with that image before it can replace the live one.
CADDY_IMAGE="showbug-caddy:$(sha256sum "$SRC/server/caddy.Dockerfile" | cut -c1-12)"
if ! docker image inspect "$CADDY_IMAGE" >/dev/null 2>&1; then
  echo "caddy: building $CADDY_IMAGE (new version of caddy.Dockerfile)"
  docker build -q -t "$CADDY_IMAGE" -f "$SRC/server/caddy.Dockerfile" "$SRC/server" >/dev/null \
    || { echo "caddy: image build failed; nothing was changed" >&2; exit 1; }
  # The Go toolchain image and its layers are over 1 GB and not needed until the next version.
  docker builder prune -f >/dev/null 2>&1 || true
  for builder in $(docker image ls --filter 'reference=caddy:*-builder' --format '{{.Repository}}:{{.Tag}}'); do docker rmi "$builder" >/dev/null 2>&1 || true; done
fi
cp "$SRC/server/Caddyfile" /etc/showbug/caddy/Caddyfile.new
docker run --rm -e "BASE=$BASE" -v /etc/showbug/caddy/Caddyfile.new:/etc/caddy/Caddyfile:ro "$CADDY_IMAGE" \
  caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1 \
  || { echo "caddy: the new Caddyfile is not valid; nothing was changed" >&2; rm -f /etc/showbug/caddy/Caddyfile.new; exit 1; }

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
# The landing page's waitlist is the API's: its own database per environment (prod's is the real one, "showbug")
# and the origins allowed to post to it. An empty value in the secret takes these defaults.
default "$ETC/api.env" WAITLIST_DB "$WAITLIST_DB"
default "$ETC/api.env" WAITLIST_ALLOWED_ORIGINS "$WAITLIST_ORIGINS"

# The web holds no database credentials: a Mongo URL or salt still in its secret never reaches the container.
secret_env "showbug/$ENV/web" "MONGODB_URI MONGODB_DB WAITLIST_IP_SALT SHOWBUG_API_URL NODE_ENV" > "$ETC/web.env"
cat >> "$ETC/web.env" <<VARS
SHOWBUG_API_URL=http://api-$ENV:8000
VARS
default "$ETC/web.env" APP_URL "https://$WEB_HOST"
default "$ETC/web.env" PUBLIC_API_URL "https://$API_HOST"

# --- MongoDB: an external cluster (e.g. Atlas). Each env's API secret carries its MONGODB_URI. --------
grep -q '^MONGODB_URI=mongodb' "$ETC/api.env" || { echo "MONGODB_URI missing in showbug/$ENV/api secret" >&2; exit 1; }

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
  if [ "$rc" -ne 0 ]; then
    case "$STAGE" in
      before) discard ;;
      after) roll_back ;;
    esac
  fi
  exit "$rc"
}

# --- the new version: built, migrated for and started next to the old one ------------------------------
API_IMG="showbug-api:$ENV" API_NEW="showbug-api:$ENV-new" WEB_IMG="showbug-web:$ENV" WEB_NEW="showbug-web:$ENV-new"
# What runs now, from the containers themselves (a tag can lag behind them); empty on a first deploy.
API_OLD="$(image_of "api-$ENV")" WEB_OLD="$(image_of "web-$ENV")"
WEB_CAND="" PARTS=(api worker) STAGE=before   # the web image to start, if any; what this deploy replaces; where it is
trap on_exit EXIT
trap 'exit 143' INT TERM HUP   # a killed deploy still goes through on_exit

# `docker build` tags only on success, so a failed build leaves the live tag alone.
docker build -q -t "$API_NEW" "$SRC/api" >/dev/null
if [ "$WEB" = web ]; then
  aws s3 cp --only-show-errors "s3://$BUCKET/deploy/$ENV/web.tar.gz" - | gunzip | docker load -q >/dev/null
  # `docker load` moves showbug-web:<env> onto the new image: it waits as -new and the tag goes back to what runs.
  docker tag "$WEB_IMG" "$WEB_NEW"
  if [ -n "$WEB_OLD" ]; then docker tag "$WEB_OLD" "$WEB_IMG"; else docker rmi "$WEB_IMG" >/dev/null; fi
  WEB_CAND="$WEB_NEW"
elif docker image inspect "$WEB_IMG" >/dev/null 2>&1; then
  WEB_CAND="$WEB_IMG"   # with noweb: the same image, the new env file
fi
[ -z "$WEB_CAND" ] || PARTS+=(web)

# Migrations run with the NEW image while the old version still serves, so they must be expand-then-contract: the
# version that runs now (and the one a rollback brings back) has to keep working on the schema they leave. Add and
# backfill in one release; tighten or remove in a later one (docs/releasing.md). Back up first when one is not additive.
docker run --rm --network "$NET" --env-file "$ETC/api.env" "$API_NEW" python -c '
import asyncio, os
from app.db.client import Mongo
async def main():
    mongo = await Mongo.connect(os.environ["MONGODB_URI"], os.environ["MONGODB_DB"])
    try:
        print("migrations applied:", await mongo.migrate())
        # The waitlist database: makes email unique only if it is not already and no address repeats. Never
        # changes a document or an index that exists; a failure here must not hold up the deploy.
        try:
            print("waitlist:", await mongo.waitlist(os.environ["WAITLIST_DB"]).ensure_indexes())
        except Exception as error:
            print("waitlist: indexes not checked,", type(error).__name__)
    finally:
        await mongo.close()
asyncio.run(main())'

install -d -o 10001 -g 10001 "/var/lib/showbug/$ENV/data"   # the image runs as uid 10001
run_api "api-$ENV-new" "$API_NEW"
run_worker "worker-$ENV-new" "$API_NEW"   # briefly two workers: claims are atomic and leased, so that is safe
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
mv /etc/showbug/caddy/Caddyfile.new /etc/showbug/caddy/Caddyfile   # checked above, so the live file is always valid
# Also replaced once if it predates log rotation, so Caddy's own log gets the limit too.
if [ "$(docker inspect caddy --format '{{index .Config.Labels "base"}}' 2>/dev/null)" != "$BASE" ] \
  || [ "$(docker inspect caddy --format '{{.Config.Image}}' 2>/dev/null)" != "$CADDY_IMAGE" ] \
  || [ "$(docker inspect caddy --format '{{index .HostConfig.LogConfig.Config "max-size"}}' 2>/dev/null)" != "$LOG_SIZE" ]; then
  docker rm -f caddy >/dev/null 2>&1 || true
  docker run -d "${LOG_OPTS[@]}" --name caddy --restart always --network "$NET" --label "base=$BASE" -e "BASE=$BASE" \
    -p 80:80 -p 443:443 -p 443:443/udp -v /etc/showbug/caddy:/etc/caddy:ro -v /var/lib/showbug/caddy:/data \
    "$CADDY_IMAGE" >/dev/null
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
healthy caddy wget -q -O /dev/null http://127.0.0.1:2019/config/   # its admin API answers once a configuration is loaded
healthy "caddy:api-$ENV" wget -q -T 3 -O /dev/null "http://api-$ENV:8000/readyz"   # by the name Caddy uses, from its side
[ -z "$WEB_CAND" ] || healthy "caddy:web-$ENV" wget -q -T 3 -O /dev/null "http://web-$ENV:3000/login"

STAGE=finished
promote "$API_IMG" "$API_NEW" "$API_OLD"
[ "$WEB_CAND" != "$WEB_NEW" ] || promote "$WEB_IMG" "$WEB_NEW" "$WEB_OLD"
docker image prune -f >/dev/null   # dangling images only: the -prev tags keep their images
echo "api: https://$API_HOST  web: https://$WEB_HOST"
