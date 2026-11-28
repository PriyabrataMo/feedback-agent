#!/bin/bash
# Redeploys the API to the EC2 machine: bundles apps/api + infra/aws/server, uploads it to the storage
# bucket, and runs infra/aws/server/deploy.sh on the machine through SSM (no SSH). See docs/deploy.md.
#   AWS_PROFILE=personal3 scripts/deploy-api-aws.sh
set -euo pipefail
cd "$(dirname "$0")/.."

: "${AWS_PROFILE:?set AWS_PROFILE (the personal account profile)}"
export AWS_REGION="${AWS_REGION:-ap-south-1}"
unset AWS_DEFAULT_PROFILE
API_HOSTS="${API_HOSTS:-api.showbugai.com 13-203-165-16.sslip.io}"
WEB_ORIGIN="${WEB_ORIGIN:-https://showbugai.com}"

BUCKET=$(aws cloudformation describe-stacks --stack-name showbug-storage \
  --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)
INSTANCE=$(aws ec2 describe-instances --filters Name=tag:Name,Values=showbug-api Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
[ -n "$BUCKET" ] && [ "$BUCKET" != None ] && [ "$INSTANCE" != None ] || { echo "bucket or instance not found" >&2; exit 1; }

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
COPYFILE_DISABLE=1 tar -czf "$TMP/api.tgz" --exclude __pycache__ \
  -C apps api/app api/pyproject.toml api/uv.lock api/Dockerfile -C ../infra/aws server
aws s3 cp --only-show-errors "$TMP/api.tgz" "s3://$BUCKET/deploy/api.tgz"

cat > "$TMP/cmd.json" <<JSON
{"commands":["set -eo pipefail","mkdir -p /opt/showbug/boot && cd /opt/showbug/boot",
"aws s3 cp --only-show-errors s3://$BUCKET/deploy/api.tgz api.tgz","tar -xzf api.tgz server/deploy.sh",
"bash server/deploy.sh $BUCKET '$API_HOSTS' $WEB_ORIGIN 2>&1 | grep -vE 'Pull|Download|Verifying|Waiting' | tail -c 4000"],
"executionTimeout":["1500"]}
JSON
CID=$(aws ssm send-command --instance-ids "$INSTANCE" --document-name AWS-RunShellScript \
  --parameters "file://$TMP/cmd.json" --query Command.CommandId --output text)
echo "deploying to $INSTANCE (command $CID)"
STATUS=Pending
for _ in $(seq 1 90); do
  sleep 10
  STATUS=$(aws ssm get-command-invocation --command-id "$CID" --instance-id "$INSTANCE" --query Status --output text 2>/dev/null || echo Pending)
  case "$STATUS" in Success|Failed|TimedOut|Cancelled) break ;; esac
done
aws ssm get-command-invocation --command-id "$CID" --instance-id "$INSTANCE" \
  --query '[StandardOutputContent,StandardErrorContent]' --output text
echo "status: $STATUS"
[ "$STATUS" = Success ]
