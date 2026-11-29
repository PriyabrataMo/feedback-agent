#!/usr/bin/env bash
# Restore drill: proves that the newest backup restores, and measures how long that takes (the RTO). Run it from a
# laptop or CI, never on the box: the week the backups start, then every quarter (infra/aws/RUNBOOK.md, "Backups").
#
#   scripts/restore-drill.sh [--dry-run] [--strict] [--db NAME] [--bucket NAME] [--src-env FILE] [--drill-env FILE]
#
# It takes the newest daily/<db>/ archive from the backup bucket, restores it with scripts/restore-mongo.sh into a scratch
# database (showbug_restore_check), compares that copy with the live database (infra/mongo/compare-restore.js), prints the
# seconds each step took, and empties the scratch database again, also when something fails.
#
#   --dry-run       download the archive and let restore-mongo.sh read it (it connects and writes nothing): checks the
#                   bucket permission, the tools and the drill user. No compare, nothing restored.
#   --strict        a difference in document counts fails the drill too. Off by default: the live database keeps being
#                   written to after the backup, so counts differ legitimately. Missing collections and different
#                   indexes or validators always fail it.
#   --db NAME       the database to drill (default showbug_app; showbug is the waitlist)
#   --bucket NAME   the backup bucket. Default: $BACKUP_BUCKET, else the BucketName output of the showbug-backup stack.
#   --src-env FILE  holds MONGODB_URI of a user that may READ the live database: the backup user.
#                   Default ~/secrets/showbug/prod-backup.env
#   --drill-env FILE holds MONGODB_URI of a user with readWrite on the scratch database and on nothing else.
#                   Default ~/secrets/showbug/drill.env
#
# Needs: the AWS CLI with a profile that may read the bucket (ReadPolicy of infra/aws/backup.cfn.yaml, or an administrator),
# jq, mongosh, and mongorestore 100.3.0 or newer (brew install mongodb-database-tools mongosh). If the cluster's access
# list names addresses, add this machine's for the length of the drill.
#
# Nothing secret is an argument. The two files are sourced in a subshell, and the URIs reach restore-mongo.sh and
# compare-restore.js through the environment, as those scripts require. They are never printed.
#
# Exit codes: 0 the drill passed, 1 it failed, 2 bad usage.

set -uo pipefail
umask 077
export LC_ALL=C

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESTORE="$HERE/restore-mongo.sh"
COMPARE="$HERE/../infra/mongo/compare-restore.js"

say() { printf '%s\n' "$*"; }
err() { printf 'restore-drill: %s\n' "$*" >&2; }
die() { err "$*"; exit 1; }
bad() { err "$*"; exit 2; }

DB=showbug_app
BUCKET="${BACKUP_BUCKET:-}"
SRC_ENV="$HOME/secrets/showbug/prod-backup.env"
DRILL_ENV="$HOME/secrets/showbug/drill.env"
DRILL_DB="${DRILL_DB:-showbug_restore_check}"
DRY=0
STRICT=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1; shift ;;
    --strict) STRICT=1; shift ;;
    --db | --bucket | --src-env | --drill-env)
      [ $# -ge 2 ] && [ "${2#-}" = "$2" ] || bad "$1 needs a value"
      case "$1" in --db) DB="$2" ;; --bucket) BUCKET="$2" ;; --src-env) SRC_ENV="$2" ;; --drill-env) DRILL_ENV="$2" ;; esac
      shift 2
      ;;
    -h | --help) sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) bad "unknown argument: $1" ;;
  esac
done

case "$DB" in '' | *[!A-Za-z0-9_-]*) bad "invalid database name: $DB" ;; esac
# The one database this script ever writes to or empties. Never a live name, whatever the environment says.
case "$DRILL_DB" in
  showbug_restore[A-Za-z0-9_-]*) ;;
  *) bad "DRILL_DB must start with showbug_restore (got $DRILL_DB)" ;;
esac
[ "$DRILL_DB" != "$DB" ] || bad "the scratch database cannot be the one being drilled"

for tool in aws jq mongosh; do command -v "$tool" >/dev/null 2>&1 || die "$tool is not installed"; done
[ -x "$RESTORE" ] || die "cannot find $RESTORE"
[ -f "$COMPARE" ] || die "cannot find $COMPARE"

# The files are the user's own secrets, outside the repo: there is nothing for shellcheck to follow.
# shellcheck source=/dev/null
read_uri() { (set -a; . "$1" >/dev/null 2>&1; printf '%s' "${MONGODB_URI:-}"); }
[ -r "$SRC_ENV" ] || die "cannot read $SRC_ENV (MONGODB_URI of the backup user; --src-env)"
[ -r "$DRILL_ENV" ] || die "cannot read $DRILL_ENV (MONGODB_URI of the drill user; --drill-env)"
SRC_URI="$(read_uri "$SRC_ENV")"
DRILL_URI="$(read_uri "$DRILL_ENV")"
[ -n "$SRC_URI" ] || die "$SRC_ENV does not set MONGODB_URI"
[ -n "$DRILL_URI" ] || die "$DRILL_ENV does not set MONGODB_URI"

if [ -z "$BUCKET" ]; then
  BUCKET="$(aws cloudformation describe-stacks --stack-name showbug-backup \
    --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)" || die "cannot read the showbug-backup stack (pass --bucket)"
  [ -n "$BUCKET" ] && [ "$BUCKET" != None ] || die "the showbug-backup stack has no BucketName output (pass --bucket)"
fi

# --- the newest archive -----------------------------------------------------------------------------------------------
listing="$(aws s3api list-objects-v2 --bucket "$BUCKET" --prefix "daily/$DB/" --output json |
  jq -r '(.Contents // []) | sort_by(.LastModified) | last // empty | "\(.Key) \(.Size) \(.LastModified)"')" ||
  die "cannot list s3://$BUCKET/daily/$DB/"
[ -n "$listing" ] || die "there is no backup under s3://$BUCKET/daily/$DB/"
read -r KEY SIZE MODIFIED <<<"$listing"
say "newest backup  $KEY ($SIZE bytes, written $MODIFIED)"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/showbug-drill.XXXXXX")" || die "cannot create a temporary directory"
SCRATCH_USED=0

# Empties the scratch database one collection at a time: readWrite may drop collections, not always a database.
drop_scratch() {
  DST_URI="$DRILL_URI" DST_DB="$DRILL_DB" mongosh --nodb --quiet --eval '
    const d = connect(process.env.DST_URI).getSiblingDB(process.env.DST_DB);
    d.getCollectionNames().filter((n) => !n.startsWith("system.")).forEach((n) => d.getCollection(n).drop());' >/dev/null 2>&1
}
# shellcheck disable=SC2329
# (called from the EXIT trap, which shellcheck 0.11 does not follow)
cleanup() {
  if [ "$SCRATCH_USED" = 1 ] && ! drop_scratch; then err "could not empty $DRILL_DB: do it by hand (every collection in it is a drill copy)"; fi
  rm -rf "$WORK"
}
trap cleanup EXIT

ARCHIVE="$WORK/$(basename "$KEY")"
t0=$SECONDS
aws s3 cp --only-show-errors "s3://$BUCKET/$KEY" "$ARCHIVE" || die "cannot download the archive (the ReadPolicy, or kms:Decrypt on the key?)"
t_fetch=$((SECONDS - t0))
say "downloaded     in ${t_fetch}s"

if [ "$DRY" = 1 ]; then
  MONGODB_URI="$DRILL_URI" "$RESTORE" "$ARCHIVE" --into "$DRILL_DB" --dry-run || die "restore-mongo.sh cannot read the archive or reach the cluster"
  say "RESULT: dry run passed. The archive downloads and reads, and the drill user connects. Nothing was written."
  exit 0
fi

# --- restore, compare ------------------------------------------------------------------------------------------------
SCRATCH_USED=1
drop_scratch || die "cannot empty $DRILL_DB with the drill user (does it have readWrite there?)"
t0=$SECONDS
MONGODB_URI="$DRILL_URI" CONFIRM_DB="$DRILL_DB" "$RESTORE" "$ARCHIVE" --into "$DRILL_DB" --yes || die "the restore failed, see above"
t_restore=$((SECONDS - t0))

t0=$SECONDS
out="$(SRC_URI="$SRC_URI" SRC_DB="$DB" DST_URI="$DRILL_URI" DST_DB="$DRILL_DB" mongosh --nodb --quiet --file "$COMPARE" 2>&1)"
rc=$?
t_compare=$((SECONDS - t0))
printf '%s\n' "$out"

case "$rc" in
  0) verdict="the copy matches the live database" ;;
  1)
    if printf '%s\n' "$out" | grep -q -E 'MISSING|DIFFER|only in the copy'; then
      die "the copy differs from the live database in more than document counts: a collection, an index or a validator"
    fi
    [ "$STRICT" != 1 ] || die "document counts differ and --strict is set"
    verdict="only document counts differ, as expected: the live database moved on after the backup" ;;
  *) die "compare-restore.js could not run (exit $rc), see above" ;;
esac

say "RESULT: PASSED. $KEY restored into $DRILL_DB; $verdict."
say "TIMING: download ${t_fetch}s + restore ${t_restore}s = $((t_fetch + t_restore))s until the data was back (the RTO to quote); compare ${t_compare}s."
