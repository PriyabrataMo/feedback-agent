#!/bin/bash
# Makes build N (docs/releasing.md): both images, API and web, from the checked-out commit, for linux/arm64 (the
# machine is a Graviton t4g). The Build workflow (.github/workflows/build.yml) runs it; a human can too.
#
#   scripts/build-images.sh <N>            build both images and write the tarballs, nothing uploaded
#   scripts/build-images.sh <N> --upload   also upload them to s3://BUCKET/builds/<N>/ (needs AWS credentials)
#
# A build is immutable. Upload order is what makes that true:
#   1. refuse when builds/<N>/manifest.json exists: that build is done and is never replaced
#   2. upload api.tar.gz and web.tar.gz (a re-run after a failure here replaces the partial upload)
#   3. upload manifest.json LAST, with If-None-Match, so S3 itself refuses it if another run got there first
# A build without manifest.json does not exist: deploys and `scripts/builds.sh list` ignore it.
#
# Environment (all optional):
#   OUT            where the tarballs and manifest.json go (default: a temporary directory, removed at exit unless set)
#   BUCKET         the storage bucket (default: the showbug-storage stack's BucketName output)
#   BUILD_BRANCH   branch name recorded in the manifest (default: the current branch; CI passes GITHUB_REF_NAME)
#   AWS_PROFILE    locally, the personal account profile. CI exports credentials from OIDC instead.
set -euo pipefail
cd "$(dirname "$0")/.."

usage() { echo "usage: build-images.sh <N> [--upload]" >&2; exit 2; }
N="${1:-}"
[[ "$N" =~ ^[1-9][0-9]*$ ]] || usage
UPLOAD=false
case "${2:-}" in --upload) UPLOAD=true ;; "") ;; *) usage ;; esac

COMMIT=$(git rev-parse HEAD)
BRANCH="${BUILD_BRANCH:-$(git rev-parse --abbrev-ref HEAD)}"
# A detached HEAD has no branch to record, and preprod and prod decide on the branch: say so instead of guessing.
[ "$BRANCH" != HEAD ] || { echo "detached HEAD: set BUILD_BRANCH to the branch this commit belongs to" >&2; exit 2; }
IS_BRANCH_BUILD=true; [ "$BRANCH" = main ] && IS_BRANCH_BUILD=false
# The images must be exactly the commit the manifest names. Uncommitted changes would ship under a commit without them.
if [ "$UPLOAD" = true ] && [ -n "$(git status --porcelain)" ]; then
  echo "the working tree has uncommitted changes: a build is one commit, so commit or stash them first" >&2
  exit 1
fi

if [ -n "${OUT:-}" ]; then
  mkdir -p "$OUT"
else
  OUT=$(mktemp -d); trap 'rm -rf "$OUT"' EXIT
fi

if [ "$UPLOAD" = true ]; then
  [ -n "${AWS_PROFILE:-}" ] || [ -n "${AWS_ACCESS_KEY_ID:-}" ] || { echo "set AWS_PROFILE (the personal account profile) or export AWS credentials" >&2; exit 1; }
  export AWS_REGION="${AWS_REGION:-ap-south-1}"
  unset AWS_DEFAULT_PROFILE
  BUCKET="${BUCKET:-$(aws cloudformation describe-stacks --stack-name showbug-storage \
    --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)}"
  [ -n "$BUCKET" ] && [ "$BUCKET" != None ] || { echo "storage bucket not found" >&2; exit 1; }
  PREFIX="builds/$N"
  # Checked before the slow part, so a re-run of a finished build fails in seconds. A listing, not a HEAD: without
  # list permission S3 answers 403 for a missing key, and that must not read as "exists".
  manifest_exists() {
    [ "$(aws s3api list-objects-v2 --bucket "$BUCKET" --prefix "$PREFIX/manifest.json" \
      --query "length(Contents[?Key=='$PREFIX/manifest.json'] || \`[]\`)" --output text)" != 0 ]
  }
  if manifest_exists; then
    echo "build $N already exists (s3://$BUCKET/$PREFIX/manifest.json). Builds are never replaced." >&2
    exit 1
  fi
fi

# --load puts the image in the local Docker, from which `docker save` writes the tarball the machine `docker load`s.
# The build number and commit go in last in both Dockerfiles, so they do not invalidate the cached layers.
build() { # build NAME CONTEXT [extra buildx args...]
  local name=$1 context=$2; shift 2
  echo "building showbug-$name:build-$N ($COMMIT, linux/arm64)"
  docker buildx build --platform linux/arm64 --load --progress plain \
    --build-arg "BUILD_NUMBER=$N" --build-arg "BUILD_COMMIT=$COMMIT" \
    -t "showbug-$name:build-$N" "$@" "$context"
  docker save "showbug-$name:build-$N" | gzip > "$OUT/$name.tar.gz"
}
# The API image's context is apps/api (its Dockerfile says so). The web image needs the whole workspace.
build api apps/api
build web . -f infra/aws/server/web.Dockerfile

sha() { sha256sum "$1" | cut -d' ' -f1; }
image_id() { docker image inspect --format '{{.Id}}' "showbug-$1:build-$N"; }
# jq builds the JSON so a commit subject with quotes or backslashes cannot break it.
jq -n \
  --argjson build "$N" \
  --arg commit "$COMMIT" \
  --arg branch "$BRANCH" \
  --arg ref "refs/heads/$BRANCH" \
  --argjson is_branch_build "$IS_BRANCH_BUILD" \
  --arg subject "$(git log -1 --format=%s)" \
  --arg author "$(git log -1 --format=%an)" \
  --arg created_at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --arg api_sha "$(sha "$OUT/api.tar.gz")" \
  --arg web_sha "$(sha "$OUT/web.tar.gz")" \
  --arg api_id "$(image_id api)" \
  --arg web_id "$(image_id web)" \
  '{build: $build, commit: $commit, branch: $branch, ref: $ref, is_branch_build: $is_branch_build,
    subject: $subject, author: $author, created_at: $created_at,
    images: {api: "showbug-api:build-\($build)", web: "showbug-web:build-\($build)"},
    image_ids: {api: $api_id, web: $web_id},
    sha256: {api: $api_sha, web: $web_sha}}' > "$OUT/manifest.json"
cat "$OUT/manifest.json"
ls -l "$OUT"

[ "$UPLOAD" = true ] || { echo "built $N in $OUT (not uploaded: pass --upload)"; exit 0; }

# Again, right before the upload: another run may have finished this number while the images were building.
if manifest_exists; then
  echo "build $N was finished by another run while this one built. Nothing uploaded." >&2
  exit 1
fi
aws s3 cp --only-show-errors "$OUT/api.tar.gz" "s3://$BUCKET/$PREFIX/api.tar.gz"
aws s3 cp --only-show-errors "$OUT/web.tar.gz" "s3://$BUCKET/$PREFIX/web.tar.gz"
# If-None-Match: * makes the write conditional on the key not existing (412 otherwise), and the build role may write the
# manifest only with that header (infra/aws/github-deploy.cfn.yaml), so even a modified copy of this script cannot
# replace a finished build.
aws s3api put-object --bucket "$BUCKET" --key "$PREFIX/manifest.json" --body "$OUT/manifest.json" \
  --content-type application/json --if-none-match '*' >/dev/null
echo "uploaded build $N to s3://$BUCKET/$PREFIX/"
