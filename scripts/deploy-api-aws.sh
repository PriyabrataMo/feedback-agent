#!/bin/bash
# Deploys ONE environment (API and web) to the EC2 machine. See docs/deploy.md.
#   AWS_PROFILE=personal3 scripts/deploy-api-aws.sh <dev|preprod|prod> [--no-web]
# It bundles apps/api + infra/aws/server, builds the web image for that environment with Docker, uploads
# both to the storage bucket, and runs infra/aws/server/deploy.sh on the machine through SSM (no SSH).
set -euo pipefail
cd "$(dirname "$0")/.."

ENV="${1:?usage: deploy-api-aws.sh <dev|preprod|prod> [--no-web]}"
WEB=web; [ "${2:-}" = --no-web ] && WEB=noweb
# Local: AWS_PROFILE names the personal account profile. CI: the OIDC step exports AWS_ACCESS_KEY_ID and friends instead.
[ -n "${AWS_PROFILE:-}" ] || [ -n "${AWS_ACCESS_KEY_ID:-}" ] || { echo "set AWS_PROFILE (the personal account profile) or export AWS credentials" >&2; exit 1; }
export AWS_REGION="${AWS_REGION:-ap-south-1}"
unset AWS_DEFAULT_PROFILE

BUCKET=$(aws cloudformation describe-stacks --stack-name showbug-storage \
  --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)
read -r INSTANCE IP <<<"$(aws ec2 describe-instances --filters Name=tag:Name,Values=showbug-api Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].[InstanceId,PublicIpAddress]' --output text)"
[ -n "$BUCKET" ] && [ "$BUCKET" != None ] && [ "$INSTANCE" != None ] || { echo "bucket or instance not found" >&2; exit 1; }
BASE="${IP//./-}.sslip.io"
# The same host names as infra/aws/server/deploy.sh and the Caddyfile.
case "$ENV" in
  dev|preprod) API_ORIGIN="https://$ENV-api.showbugai.com" WEB_ORIGIN="https://$ENV.showbugai.com" ;;
  prod)        API_ORIGIN="https://api.showbugai.com"    WEB_ORIGIN="https://app.showbugai.com" ;;
  *) echo "unknown environment: $ENV" >&2; exit 2 ;;
esac

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
COPYFILE_DISABLE=1 tar -czf "$TMP/api.tgz" --exclude __pycache__ \
  -C apps api/app api/pyproject.toml api/uv.lock api/Dockerfile -C ../infra/aws server
aws s3 cp --only-show-errors "$TMP/api.tgz" "s3://$BUCKET/deploy/$ENV/api.tgz"

if [ "$WEB" = web ]; then
  # The public API and site URLs are baked into the browser bundle, so each environment has its own image.
  docker build -q --platform linux/arm64 -f infra/aws/server/web.Dockerfile -t "showbug-web:$ENV" \
    --build-arg "NEXT_PUBLIC_API_URL=${PUBLIC_API_ORIGIN:-$API_ORIGIN}" \
    --build-arg "NEXT_PUBLIC_SITE_URL=${PUBLIC_WEB_ORIGIN:-$WEB_ORIGIN}" . >/dev/null
  docker save "showbug-web:$ENV" | gzip > "$TMP/web.tar.gz"
  aws s3 cp --only-show-errors "$TMP/web.tar.gz" "s3://$BUCKET/deploy/$ENV/web.tar.gz"
fi

DIR="/opt/showbug/$ENV"
cat > "$TMP/cmd.json" <<JSON
{"commands":["set -eo pipefail","rm -rf $DIR && mkdir -p $DIR && cd $DIR",
"aws s3 cp --only-show-errors s3://$BUCKET/deploy/$ENV/api.tgz /tmp/showbug-$ENV.tgz && tar -xzf /tmp/showbug-$ENV.tgz && rm /tmp/showbug-$ENV.tgz",
"bash server/deploy.sh $ENV $BUCKET $BASE $WEB 2>&1 | grep -vE 'Pull|Download|Verifying|Waiting' | tail -c 4000"],
"executionTimeout":["1500"]}
JSON
CID=$(aws ssm send-command --instance-ids "$INSTANCE" --document-name AWS-RunShellScript \
  --parameters "file://$TMP/cmd.json" --query Command.CommandId --output text)
echo "deploying $ENV to $INSTANCE (command $CID)"
STATUS=Pending
for _ in $(seq 1 150); do
  sleep 10
  STATUS=$(aws ssm get-command-invocation --command-id "$CID" --instance-id "$INSTANCE" --query Status --output text 2>/dev/null || echo Pending)
  case "$STATUS" in Success|Failed|TimedOut|Cancelled) break ;; esac
done
aws ssm get-command-invocation --command-id "$CID" --instance-id "$INSTANCE" \
  --query '[StandardOutputContent,StandardErrorContent]' --output text
echo "status: $STATUS"
[ "$STATUS" = Success ]
