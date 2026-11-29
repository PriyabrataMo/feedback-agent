#!/usr/bin/env bash
# Database backups to S3, run on the box by showbug-backup.timer (infra/aws/server/). Setup, checks and restore:
# infra/aws/RUNBOOK.md, "Backups".
#
# It runs every hour and backs a database up only when that database's newest archive in the bucket is older than
# BACKUP_DUE_AFTER_HOURS (23). That gives one archive a day at a steady hour, retries a failed night within the hour
# instead of a day later, and lets every run end the same way: it publishes how old the oldest "newest backup" is
# (CloudWatch Showbug/Backup NewestBackupAgeHours), which infra/aws/monitoring.cfn.yaml alarms on. An alarm cannot look
# back 26 hours, so the age is a number the alarm reads rather than an absence it would have to notice.
#
# For each database that is due (BACKUP_DBS, default: the prod API's showbug_app and the prod waitlist, showbug):
#   1. scripts/backup-mongo.sh dumps it (gzip archive; it refuses a dump with no collections).
#   2. The archive must not be under BACKUP_MIN_PERCENT (50) percent of the previous one. A database that suddenly
#      halves is something to look at, not a backup to keep: it is not uploaded and stays in the staging directory.
#      BACKUP_ALLOW_SHRINK=1 accepts it, once (after a retention purge, say).
#   3. It is uploaded with SSE-KMS to daily/<db>/<archive>, and to monthly/<db>/ too when that month has none yet.
#   4. The bucket is listed again, and the new object must be there at the size that was uploaded.
#
# The Mongo URI comes from Secrets Manager (BACKUP_SECRET_ID, key MONGODB_URI: a user with the read role on the databases
# above and nothing else). It lives in a shell variable and in the environment of the one dump command, never in an
# argument, which every user of the machine can see in ps. Nothing here prints it.
#
# Tools: mongodump from PATH when the box has it, else a container from a pinned image that carries the MongoDB Database
# Tools (MONGO_TOOLS_IMAGE; about 1.2 GB on disk, pulled once). The dump then runs with the work directories mounted at
# the same paths, because backup-mongo.sh hands the tool paths.
#
# Environment (systemd reads /etc/showbug/backup.env, which infra/aws/server/install-backup.sh writes):
#   BACKUP_BUCKET, BACKUP_KMS_KEY_ID   required: the BucketName and KeyArn outputs of infra/aws/backup.cfn.yaml
#   BACKUP_DBS, BACKUP_SECRET_ID, BACKUP_WORK_DIR, BACKUP_DUE_AFTER_HOURS, BACKUP_MIN_PERCENT, BACKUP_MIN_BYTES,
#   MONGO_TOOLS_IMAGE, BACKUP_MONGO (path of backup-mongo.sh, default: next to this file)
#
# Exit 0 when nothing failed, 1 otherwise (systemd then shows the unit as failed; the details are in the journal).

set -euo pipefail
umask 077
export LC_ALL=C

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_MONGO="${BACKUP_MONGO:-$HERE/backup-mongo.sh}"
: "${BACKUP_BUCKET:?BACKUP_BUCKET is not set (infra/aws/server/install-backup.sh writes /etc/showbug/backup.env)}"
: "${BACKUP_KMS_KEY_ID:?BACKUP_KMS_KEY_ID is not set (infra/aws/server/install-backup.sh writes /etc/showbug/backup.env)}"
DBS="${BACKUP_DBS:-showbug_app showbug}"
SECRET_ID="${BACKUP_SECRET_ID:-showbug/prod/backup}"
WORK="${BACKUP_WORK_DIR:-/var/lib/showbug/backup}"
DUE_AFTER=$((${BACKUP_DUE_AFTER_HOURS:-23} * 3600))
MIN_PERCENT="${BACKUP_MIN_PERCENT:-50}"
MIN_BYTES="${BACKUP_MIN_BYTES:-64}" # backup-mongo.sh already refuses a dump with no collections; this only catches a gzip with nothing in it
IMAGE="${MONGO_TOOLS_IMAGE:-mongo:8.0.38}"
STAGE="$WORK/staging" # archives wait here; a refused one stays until the next run
TMP="$WORK/tmp"       # backup-mongo.sh's private files, which hold the URI for the length of a dump

log() { printf '%s backup: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

for db in $DBS; do
  case "$db" in '' | *[!A-Za-z0-9_-]*) log "BACKUP_DBS has an invalid database name: $db"; exit 2 ;; esac
done

# "<epoch> <size> <key>" of the newest archive of a database, or nothing when it has none. Listing needs no read access.
newest() {
  aws s3api list-objects-v2 --bucket "$BACKUP_BUCKET" --prefix "daily/$1/" --output json |
    jq -r '(.Contents // []) | sort_by(.LastModified) | last // empty
      | "\(.LastModified | sub("\\.[0-9]+"; "") | sub("\\+00:00$"; "Z") | fromdateiso8601) \(.Size) \(.Key)"'
}

put() { # file, key
  aws s3 cp --only-show-errors --sse aws:kms --sse-kms-key-id "$BACKUP_KMS_KEY_ID" "$1" "s3://$BACKUP_BUCKET/$2" ||
    { log "upload of $2 failed"; return 1; }
}

has_object() { # key prefix
  # shellcheck disable=SC2016
  # (the backticks are JMESPath's literal syntax, not a command substitution)
  [ "$(aws s3api list-objects-v2 --bucket "$BACKUP_BUCKET" --prefix "$1" --max-keys 1 --query 'length(Contents || `[]`)' --output text)" != 0 ]
}

backup_one() { # database
  local db="$1" archive="" f size name prev prev_size listed got_size got_key
  rm -rf "$STAGE"
  install -d -m 700 "$STAGE"
  MONGODB_URI="$URI" BACKUP_DIR="$STAGE" TMPDIR="$TMP" MONGODUMP_BIN="$TOOL" "$BACKUP_MONGO" --db "$db" ||
    { log "$db: backup-mongo.sh failed"; return 1; }
  for f in "$STAGE"/showbug-"$db"-*.archive.gz; do archive="$f"; done
  [ -f "$archive" ] || { log "$db: no archive was written"; return 1; }
  size="$(wc -c <"$archive" | tr -d '[:space:]')"
  name="$(basename "$archive")"
  if [ "$size" -lt "$MIN_BYTES" ]; then
    log "$db: $name is only $size bytes (under $MIN_BYTES): not uploaded, kept in $STAGE"
    return 1
  fi
  prev="$(newest "$db")" || { log "$db: cannot list the bucket"; return 1; }
  read -r _ prev_size _ <<<"$prev"
  if [ -n "$prev_size" ] && [ $((size * 100)) -lt $((prev_size * MIN_PERCENT)) ] && [ "${BACKUP_ALLOW_SHRINK:-0}" != 1 ]; then
    log "$db: $name is $size bytes, under $MIN_PERCENT percent of the previous archive's $prev_size: NOT uploaded, kept in $STAGE. Look at the database first; BACKUP_ALLOW_SHRINK=1 accepts it."
    return 1
  fi
  put "$archive" "daily/$db/$name" || return 1
  if ! has_object "monthly/$db/showbug-$db-$(date -u +%Y%m)"; then
    put "$archive" "monthly/$db/$name" || return 1
  fi
  listed="$(newest "$db")" || { log "$db: cannot list the bucket"; return 1; }
  read -r _ got_size got_key <<<"$listed"
  if [ "$got_key" != "daily/$db/$name" ] || [ "$got_size" != "$size" ]; then
    log "$db: $name is not in the bucket at $size bytes after the upload"
    return 1
  fi
  printf '%s %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$name" "$size" >"$WORK/last-success-$db"
  rm -f "$archive"
  log "$db: uploaded $name ($size bytes) to s3://$BACKUP_BUCKET/daily/$db/"
}

run_due() { # the databases to back up, as a list of names
  local db rc=0
  install -d -m 700 "$WORK" "$TMP" || { log "cannot create $WORK"; return 1; }
  URI="$(aws secretsmanager get-secret-value --secret-id "$SECRET_ID" --query SecretString --output text |
    jq -er .MONGODB_URI 2>/dev/null)" || { log "cannot read MONGODB_URI from the secret $SECRET_ID"; return 1; }
  TOOL="$(command -v mongodump || true)"
  if [ -z "$TOOL" ]; then
    TOOL="$TMP/mongodump"
    if ! printf '#!/bin/sh\nexec docker run --rm --memory 300m --entrypoint mongodump -v "%s:%s" -v "%s:%s" "%s" "$@"\n' \
      "$TMP" "$TMP" "$STAGE" "$STAGE" "$IMAGE" >"$TOOL" || ! chmod 700 "$TOOL"; then
      log "cannot write $TOOL"
      return 1
    fi
  fi
  for db in $1; do backup_one "$db" || rc=1; done
  return "$rc"
}

# The age in hours of the oldest "newest backup" (9999 when a database has none), as a CloudWatch metric.
publish_age() {
  local worst=0 db last epoch age hours
  for db in $DBS; do
    last="$(newest "$db")" || { log "cannot list the bucket"; return 1; }
    read -r epoch _ <<<"$last"
    if [ -z "$epoch" ]; then worst=$((9999 * 3600)); break; fi
    age=$(($(date -u +%s) - epoch))
    if [ "$age" -gt "$worst" ]; then worst="$age"; fi
  done
  hours="$(awk -v s="$worst" 'BEGIN { printf "%.1f", s / 3600 }')"
  aws cloudwatch put-metric-data --namespace Showbug/Backup --metric-name NewestBackupAgeHours --unit None --value "$hours" ||
    { log "cannot publish the backup age"; return 1; }
  log "the oldest newest backup is $hours hours old"
}

rm -rf "$TMP"
trap 'rm -rf "$TMP"' EXIT
failed=0
due=""
for db in $DBS; do
  last="$(newest "$db")" || { log "cannot list the bucket, so nothing can be decided"; exit 1; }
  read -r epoch _ <<<"$last"
  if [ -z "$epoch" ] || [ $(($(date -u +%s) - epoch)) -ge "$DUE_AFTER" ]; then due="$due $db"; fi
done
if [ -n "$due" ]; then
  log "due:$due"
  run_due "$due" || failed=1
else
  log "nothing is due"
fi
publish_age || failed=1
exit "$failed"
