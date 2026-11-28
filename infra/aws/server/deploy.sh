#!/bin/bash
# Runs ON the EC2 machine (as root, through SSM). Fetches the bundle scripts/deploy-api-aws.sh uploaded,
# builds the image, writes the env file from Secrets Manager, migrates, and (re)starts the containers.
# Prints names and statuses only, never a secret value.
set -euo pipefail

BUCKET="$1"          # the storage bucket; the bundle is at s3://$BUCKET/deploy/api.tgz
API_HOSTS="$2"       # space-separated host names Caddy serves
WEB_ORIGIN="$3"      # https origin of the dashboard, for invite and ticket links
REGION="${AWS_REGION:-ap-south-1}"
SECRET_ID="showbug/prod/api"

rm -rf /opt/showbug/src && mkdir -p /opt/showbug/src
aws s3 cp --only-show-errors "s3://$BUCKET/deploy/api.tgz" /opt/showbug/api.tgz
tar -xzf /opt/showbug/api.tgz -C /opt/showbug/src
docker build -q -t showbug-api:new /opt/showbug/src/api

# The secret is one JSON object of NAME: value. Everything that is not a secret is written here.
umask 077
aws secretsmanager get-secret-value --region "$REGION" --secret-id "$SECRET_ID" --query SecretString --output text \
  | jq -r 'to_entries[] | "\(.key)=\(.value)"' > /etc/showbug/api.env
cat >> /etc/showbug/api.env <<EOF
APP_ENV=production
MONGODB_DB=showbug_app
STORAGE_BACKEND=s3
S3_BUCKET=$BUCKET
S3_REGION=$REGION
S3_KEY_PREFIX=showbug
AWS_DEFAULT_REGION=$REGION
DATA_DIR=/data
DASHBOARD_BASE_URL=$WEB_ORIGIN
FORWARDED_ALLOW_IPS=*
EOF

docker network inspect showbug >/dev/null 2>&1 || docker network create showbug >/dev/null

# MongoDB on this machine, as a one-node replica set (the API uses transactions). It has no published
# port: only containers on the "showbug" network reach it. Skipped when the secret points elsewhere
# (for example an Atlas mongodb+srv address).
if grep -q '^MONGODB_URI=mongodb://mongo:' /etc/showbug/api.env; then
  mkdir -p /var/lib/showbug/mongo
  if ! docker ps --format '{{.Names}}' | grep -qx mongo; then
    docker rm -f mongo >/dev/null 2>&1 || true
    docker run -d --name mongo --hostname mongo --restart always --network showbug \
      -v /var/lib/showbug/mongo:/data/db mongo:8 \
      --replSet rs0 --bind_ip_all --wiredTigerCacheSizeGB 0.25 >/dev/null
  fi
  for _ in $(seq 1 30); do
    docker exec mongo mongosh --quiet --eval 'try { rs.status().ok } catch (e) { rs.initiate({_id:"rs0",members:[{_id:0,host:"mongo:27017"}]}).ok }' >/dev/null 2>&1 \
      && docker exec mongo mongosh --quiet --eval 'db.hello().isWritablePrimary' 2>/dev/null | grep -q true && break
    sleep 2
  done
  echo "mongo: $(docker exec mongo mongosh --quiet --eval 'db.hello().isWritablePrimary ? "primary" : "not ready"' 2>&1 | tail -1)"
fi

# Migrations first: the production API refuses to start while they are behind.
docker run --rm --network showbug --env-file /etc/showbug/api.env showbug-api:new python -c '
import asyncio, os
from app.db.client import Mongo
async def main():
    mongo = await Mongo.connect(os.environ["MONGODB_URI"], os.environ["MONGODB_DB"])
    try:
        print("migrations applied:", await mongo.migrate())
    finally:
        await mongo.close()
asyncio.run(main())'

docker tag showbug-api:new showbug-api:live
docker rm -f api >/dev/null 2>&1 || true
# The instance role supplies the S3 credentials; hop limit 2 lets a container reach the metadata service.
docker run -d --name api --restart always --network showbug --env-file /etc/showbug/api.env \
  -v /var/lib/showbug/data:/data showbug-api:live >/dev/null

cp /opt/showbug/src/server/Caddyfile /etc/showbug/Caddyfile
docker rm -f caddy >/dev/null 2>&1 || true
docker run -d --name caddy --restart always --network showbug -p 80:80 -p 443:443 -p 443:443/udp \
  -e API_HOSTS="$API_HOSTS" -v /etc/showbug/Caddyfile:/etc/caddy/Caddyfile:ro \
  -v /var/lib/showbug/caddy:/data caddy:2-alpine >/dev/null

for _ in $(seq 1 30); do
  if docker exec api python -c 'import urllib.request,sys; sys.exit(0 if urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=3).status == 200 else 1)' 2>/dev/null; then
    echo "api: healthy"; docker image prune -f >/dev/null; exit 0
  fi
  sleep 2
done
echo "api: NOT healthy"; docker logs --tail 40 api 2>&1 | sed -E 's#(mongodb(\+srv)?://)[^@ ]+@#\1<hidden>@#g'
exit 1
