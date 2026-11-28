#!/bin/bash
# Runs ON the EC2 machine (as root, through SSM) from the unpacked bundle: deploy.sh <env> <bucket> <base> <web|noweb>
# Deploys ONE environment and leaves the others running. Safe to run again. Prints names and statuses,
# never a secret value.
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

# --- API: build, migrate (it refuses to start while migrations are behind), replace the container -----
docker build -q -t "showbug-api:$ENV" "$SRC/api" >/dev/null
docker run --rm --network "$NET" --env-file "$ETC/api.env" "showbug-api:$ENV" python -c '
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
docker rm -f "api-$ENV" >/dev/null 2>&1 || true
[ "$ENV" = prod ] && docker rm -f api >/dev/null 2>&1 || true   # the container from before there were environments
# The instance role supplies the S3 credentials (metadata hop limit 2 lets a container reach it).
docker run -d --name "api-$ENV" --restart always --network "$NET" --memory 400m --env-file "$ETC/api.env" \
  -v "/var/lib/showbug/$ENV/data:/data" "showbug-api:$ENV" >/dev/null

# --- delivery worker: same image and env file; sends tickets and webhooks (docs/integrations.md) ------
# It touches its heartbeat file on every claim loop; stale for 3 minutes means stuck. SIGTERM drains it.
WORKER_ALIVE='import os,sys,time; sys.exit(0 if time.time() - os.path.getmtime("/tmp/showbug-worker.alive") < 180 else 1)'
docker rm -f "worker-$ENV" >/dev/null 2>&1 || true
docker run -d --name "worker-$ENV" --restart always --network "$NET" --memory 300m --env-file "$ETC/api.env" \
  --stop-timeout 30 --health-cmd "python -c '$WORKER_ALIVE'" --health-interval 30s --health-retries 3 \
  -v "/var/lib/showbug/$ENV/data:/data" "showbug-api:$ENV" python -m app.worker >/dev/null

# --- web: the image scripts/deploy-api-aws.sh built for this environment -----------------------------
if [ "$WEB" = web ]; then
  aws s3 cp --only-show-errors "s3://$BUCKET/deploy/$ENV/web.tar.gz" - | gunzip | docker load -q >/dev/null
fi
if docker image inspect "showbug-web:$ENV" >/dev/null 2>&1; then   # with noweb: the same image, the new env file
  WEB=web
  docker rm -f "web-$ENV" >/dev/null 2>&1 || true
  docker run -d --name "web-$ENV" --restart always --network "$NET" --memory 300m --env-file "$ETC/web.env" \
    "showbug-web:$ENV" >/dev/null
fi

# --- Caddy: one container for every environment; a deploy reloads it ---------------------------------
mv /etc/showbug/caddy/Caddyfile.new /etc/showbug/caddy/Caddyfile   # checked above, so the live file is always valid
if [ "$(docker inspect caddy --format '{{index .Config.Labels "base"}}' 2>/dev/null)" != "$BASE" ] \
  || [ "$(docker inspect caddy --format '{{.Config.Image}}' 2>/dev/null)" != "$CADDY_IMAGE" ]; then
  docker rm -f caddy >/dev/null 2>&1 || true
  docker run -d --name caddy --restart always --network "$NET" --label "base=$BASE" -e "BASE=$BASE" \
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

# --- health -----------------------------------------------------------------------------------------
healthy() {  # container, command that exits 0 when it answers
  for _ in $(seq 1 30); do
    if docker exec "$1" "${@:2}" 2>/dev/null; then echo "$1: healthy"; return 0; fi
    sleep 2
  done
  # A status line only. This output ends up in a public Actions log, and container logs can hold anything a request
  # carried, so they stay on the box: `docker logs --tail 40 <name>` over SSM.
  echo "$1: NOT healthy ($(docker inspect "$1" --format 'state={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} exit={{.State.ExitCode}} restarts={{.RestartCount}}' 2>/dev/null || echo 'container not found'))"
  return 1
}
healthy "api-$ENV" python -c 'import urllib.request,sys; sys.exit(0 if urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=3).status == 200 else 1)'
healthy "worker-$ENV" python -c "$WORKER_ALIVE"
[ "$WEB" != web ] || healthy "web-$ENV" node -e 'fetch("http://127.0.0.1:3000/login").then(r=>process.exit(r.ok?0:1),()=>process.exit(1))'
healthy caddy wget -q -O /dev/null http://127.0.0.1:2019/config/   # its admin API answers once a configuration is loaded
docker image prune -f >/dev/null
echo "api: https://$API_HOST  web: https://$WEB_HOST"
