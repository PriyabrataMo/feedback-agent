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
SRC="$(cd "$(dirname "$0")/.." && pwd)"   # the unpacked bundle: api/ and server/
ETC="/etc/showbug/$ENV" NET="showbug-$ENV" MONGO_ETC=/etc/showbug/mongo
umask 077
install -d -m 700 "$ETC" "$MONGO_ETC" /etc/showbug/caddy
docker network inspect showbug >/dev/null 2>&1 || docker network create showbug >/dev/null
docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null

# --- env files: the secret's non-empty values, then what is fixed per environment ---------------------
secret_env() {  # secret id, names the secret may not set
  aws secretsmanager get-secret-value --region "$REGION" --secret-id "$1" --query SecretString --output text \
    | jq -r --arg fixed "$2" 'to_entries[] | select(.value != "" and (.key | IN($fixed | split(" ")[]) | not)) | "\(.key)=\(.value)"'
}
default() { grep -q "^$2=" "$1" || echo "$2=$3" >> "$1"; }   # file, name, value used when the secret has none

secret_env "showbug/$ENV/api" "APP_ENV MONGODB_DB STORAGE_BACKEND S3_BUCKET S3_REGION S3_KEY_PREFIX DATA_DIR" > "$ETC/api.env"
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
VARS
default "$ETC/api.env" DASHBOARD_BASE_URL "https://$WEB_HOST"

secret_env "showbug/$ENV/web" "MONGODB_DB SHOWBUG_API_URL NODE_ENV" > "$ETC/web.env"
cat >> "$ETC/web.env" <<VARS
MONGODB_DB=$WAITLIST_DB
SHOWBUG_API_URL=http://api-$ENV:8000
VARS
default "$ETC/web.env" APP_URL "https://$WEB_HOST"
default "$ETC/web.env" PUBLIC_API_URL "https://$API_HOST"

# --- MongoDB: one container, a one-node replica set with authentication, one user per environment ----
mongo_js() { docker exec -e ROOT_PW -e U -e P -e DBS mongo mongosh --quiet --eval "$1"; }
mongo_user() {  # env file, databases: the user in that file's MONGODB_URI may use those databases only
  local creds; creds=$(sed -n 's#^MONGODB_URI=mongodb://\([^@/]*\)@mongo:.*#\1#p' "$1")
  # The user name carries the environment, so one environment's secret cannot take over another's user.
  case "$creds" in showbug_"$ENV":*|showbug_"$ENV"_web:*) ;; *)
    echo "MONGODB_URI in $1 must use showbug_$ENV or showbug_${ENV}_web: run scripts/aws-secrets-bootstrap.sh" >&2; exit 1 ;;
  esac
  U="${creds%%:*}" P="${creds#*:}" DBS="$2" mongo_js '
    const a = db.getSiblingDB("admin"); a.auth("root", process.env.ROOT_PW);
    const roles = process.env.DBS.split(",").flatMap(d => [{role: "readWrite", db: d}, {role: "dbAdmin", db: d}]);
    const u = process.env.U, pwd = process.env.P;
    if (a.getUser(u)) a.updateUser(u, {pwd, roles}); else a.createUser({user: u, pwd, roles});' >/dev/null
  echo "mongo user ${creds%%:*}: $2"
}
# Skipped when the secret points at a database that is not on this machine.
if grep -q '^MONGODB_URI=mongodb://[^/]*mongo:' "$ETC/api.env"; then
  [ -f "$MONGO_ETC/root.pw" ] || openssl rand -hex 24 > "$MONGO_ETC/root.pw"
  if [ ! -f "$MONGO_ETC/keyfile" ]; then
    openssl rand -base64 756 > "$MONGO_ETC/keyfile"; chmod 400 "$MONGO_ETC/keyfile"; chown 999:999 "$MONGO_ETC/keyfile"
  fi
  export ROOT_PW; ROOT_PW=$(cat "$MONGO_ETC/root.pw")
  if [ "$(docker inspect mongo --format '{{index .Config.Labels "auth"}}' 2>/dev/null)" != on ]; then
    docker rm -f mongo >/dev/null 2>&1 || true
    install -d /var/lib/showbug/mongo
    docker run -d --name mongo --hostname mongo --restart always --network showbug --label auth=on --memory 600m \
      -v /var/lib/showbug/mongo:/data/db -v "$MONGO_ETC/keyfile:/etc/mongo-keyfile:ro" mongo:8 \
      --replSet rs0 --bind_ip_all --wiredTigerCacheSizeGB 0.25 --keyFile /etc/mongo-keyfile >/dev/null
  fi
  docker network connect "$NET" mongo 2>/dev/null || true
  # First run: initiate the set and create root through the localhost exception. Later runs: just sign in.
  for _ in $(seq 1 40); do
    mongo_js '
      const a = db.getSiblingDB("admin");
      try { a.auth("root", process.env.ROOT_PW) } catch (e) {
        try { rs.initiate({_id: "rs0", members: [{_id: 0, host: "mongo:27017"}]}) } catch (e2) {}
        a.createUser({user: "root", pwd: process.env.ROOT_PW, roles: ["root"]}); a.auth("root", process.env.ROOT_PW);
      }
      quit(db.hello().isWritablePrimary ? 0 : 1)' >/dev/null 2>&1 && break
    sleep 2
  done
  mongo_user "$ETC/api.env" "$DB"
  mongo_user "$ETC/web.env" "$WAITLIST_DB"
fi

# --- API: build, migrate (it refuses to start while migrations are behind), replace the container -----
docker build -q -t "showbug-api:$ENV" "$SRC/api" >/dev/null
docker run --rm --network "$NET" --env-file "$ETC/api.env" "showbug-api:$ENV" python -c '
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
docker rm -f "api-$ENV" >/dev/null 2>&1 || true
[ "$ENV" = prod ] && docker rm -f api >/dev/null 2>&1 || true   # the container from before there were environments
# The instance role supplies the S3 credentials (metadata hop limit 2 lets a container reach it).
docker run -d --name "api-$ENV" --restart always --network "$NET" --memory 400m --env-file "$ETC/api.env" \
  -v "/var/lib/showbug/$ENV/data:/data" "showbug-api:$ENV" >/dev/null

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
cp "$SRC/server/Caddyfile" /etc/showbug/caddy/Caddyfile
if [ "$(docker inspect caddy --format '{{index .Config.Labels "base"}}' 2>/dev/null)" != "$BASE" ]; then
  docker rm -f caddy >/dev/null 2>&1 || true
  docker run -d --name caddy --restart always --network "$NET" --label "base=$BASE" -e "BASE=$BASE" \
    -p 80:80 -p 443:443 -p 443:443/udp -v /etc/showbug/caddy:/etc/caddy:ro -v /var/lib/showbug/caddy:/data \
    caddy:2-alpine >/dev/null
fi
docker network connect "$NET" caddy 2>/dev/null || true
docker exec caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1

# --- health -----------------------------------------------------------------------------------------
healthy() {  # container, command that exits 0 when it answers
  for _ in $(seq 1 30); do
    if docker exec "$1" "${@:2}" 2>/dev/null; then echo "$1: healthy"; return 0; fi
    sleep 2
  done
  echo "$1: NOT healthy"; docker logs --tail 40 "$1" 2>&1 | sed -E 's#(mongodb(\+srv)?://)[^@ ]+@#\1<hidden>@#g'
  return 1
}
healthy "api-$ENV" python -c 'import urllib.request,sys; sys.exit(0 if urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=3).status == 200 else 1)'
[ "$WEB" != web ] || healthy "web-$ENV" node -e 'fetch("http://127.0.0.1:3000/login").then(r=>process.exit(r.ok?0:1),()=>process.exit(1))'
docker image prune -f >/dev/null
echo "api: https://$API_HOST  web: https://$WEB_HOST"
