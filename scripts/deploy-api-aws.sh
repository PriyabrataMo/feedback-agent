#!/bin/bash
# Deploys ONE build to ONE environment on the EC2 machine. See docs/releasing.md and docs/deploy.md.
#   AWS_PROFILE=personal3 scripts/deploy-api-aws.sh <dev|preprod|prod> <build> [both|api|web] [--force]
# The build's images are already in the bucket (builds/<N>/, made by build.yml): nothing is built here. This uploads the
# deploy machinery (infra/aws/server from this checkout, which is main in CI) with a server/build.env naming the build
# and components, and sends the fixed SSM document showbug-deploy (infra/aws/github-deploy.cfn.yaml). The document
# unpacks the bundle and runs infra/aws/server/deploy.sh on the machine, which loads the build's images (no SSH, no
# free-form command).
# First it runs `scripts/builds.sh check`: preprod and prod refuse branch builds, and prod refuses a component that has
# not passed preprod. --force skips that check. The workflow passes it once it has run the check itself.
set -euo pipefail
cd "$(dirname "$0")/.."

usage="usage: deploy-api-aws.sh <dev|preprod|prod> <build> [both|api|web] [--force]"
ENV="${1:?$usage}" BUILD="${2:?$usage}" COMPONENTS=both FORCE=no
shift 2
for a in "$@"; do
  case "$a" in both|api|web) COMPONENTS="$a" ;; --force) FORCE=yes ;; *) echo "$usage" >&2; exit 2 ;; esac
done
case "$ENV" in dev|preprod|prod) ;; *) echo "unknown environment: $ENV" >&2; exit 2 ;; esac
[[ "$BUILD" =~ ^[1-9][0-9]*$ ]] || { echo "a build is a number, not: $BUILD" >&2; exit 2; }
# Local: AWS_PROFILE names the personal account profile. CI: the OIDC step exports AWS_ACCESS_KEY_ID and friends instead.
[ -n "${AWS_PROFILE:-}" ] || [ -n "${AWS_ACCESS_KEY_ID:-}" ] || { echo "set AWS_PROFILE (the personal account profile) or export AWS credentials" >&2; exit 1; }
export AWS_REGION="${AWS_REGION:-ap-south-1}"
unset AWS_DEFAULT_PROFILE

BUCKET=$(aws cloudformation describe-stacks --stack-name showbug-storage \
  --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)
INSTANCE=$(aws ec2 describe-instances --filters Name=tag:Name,Values=showbug-api Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
[ -n "$BUCKET" ] && [ "$BUCKET" != None ] && [ "$INSTANCE" != None ] || { echo "bucket or instance not found" >&2; exit 1; }
export BUCKET

if [ "$FORCE" = no ]; then
  scripts/builds.sh check "$ENV" "$BUILD" "$COMPONENTS" || { echo "not deployed. --force deploys it anyway" >&2; exit 1; }
fi

# The machinery only: app code reaches the box as the build's images. The test harness stays behind.
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
cp -R infra/aws/server "$TMP/server"
rm -rf "$TMP/server/test" "$TMP/server/test-deploy.sh"
printf 'BUILD=%s\nCOMPONENTS=%s\n' "$BUILD" "$COMPONENTS" > "$TMP/server/build.env"
COPYFILE_DISABLE=1 tar -czf "$TMP/bundle.tgz" -C "$TMP" server
# deploy/<env>/api.tgz is the name the document fetches (and the only place this environment's role may upload).
aws s3 cp --only-show-errors "$TMP/bundle.tgz" "s3://$BUCKET/deploy/$ENV/api.tgz"

# showbug-deploy is a fixed document: it takes only these two enumerated values, fetches deploy/$ENV/api.tgz, unpacks it to
# /opt/showbug/$ENV and runs server/deploy.sh (it works out the machine's sslip.io base name itself). It stops after 1500 s.
# Web=noweb for an API-only deploy. A web-only one also sends Web=web: deploy.sh takes the components from build.env.
WEB=web; [ "$COMPONENTS" != api ] || WEB=noweb
CID=$(aws ssm send-command --instance-ids "$INSTANCE" --document-name showbug-deploy \
  --parameters "Env=$ENV,Web=$WEB" --query Command.CommandId --output text)
echo "deploying build $BUILD ($COMPONENTS) to $ENV on $INSTANCE (command $CID)"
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
