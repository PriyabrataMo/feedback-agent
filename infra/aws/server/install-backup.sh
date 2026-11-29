#!/bin/bash
# Installs the backup job on the box. Runs ON the box as root (SSM Run Command), once, and again whenever one of the
# files below changes. infra/aws/RUNBOOK.md, "Backups", has the commands, including how the files reach S3 first.
#   install-backup.sh STORAGE_BUCKET BACKUP_BUCKET BACKUP_KMS_KEY_ARN
# STORAGE_BUCKET holds the files under deploy/backup/ (the instance role may read deploy/*): backup-nightly.sh and
# backup-mongo.sh from scripts/, and showbug-backup.service, showbug-backup.timer and this file from infra/aws/server/.
# Safe to run again. It prints names, never a secret: the one secret the job needs is read from Secrets Manager when it runs.
set -euo pipefail

STORAGE_BUCKET="${1:?usage: install-backup.sh STORAGE_BUCKET BACKUP_BUCKET BACKUP_KMS_KEY_ARN}"
BACKUP_BUCKET="${2:?usage: install-backup.sh STORAGE_BUCKET BACKUP_BUCKET BACKUP_KMS_KEY_ARN}"
KMS_KEY="${3:?usage: install-backup.sh STORAGE_BUCKET BACKUP_BUCKET BACKUP_KMS_KEY_ARN}"
REGION="${AWS_REGION:-ap-south-1}"
DIR=/opt/showbug/backup

# Without a mongodump on the box the dump runs in a container, whose image is about 1.2 GB: say so before the disk fills.
if ! command -v mongodump >/dev/null 2>&1; then
  free_gb="$(df -BG --output=avail / | tail -n 1 | tr -dc '0-9')"
  echo "no mongodump on the box: the first backup pulls a tools image of about 1.2 GB ($free_gb GB free on /)"
  [ "$free_gb" -ge 3 ] || { echo "less than 3 GB free: free space first (docker image prune), or install mongodump" >&2; exit 1; }
fi

install -d -m 755 "$DIR"
aws s3 cp --only-show-errors --recursive "s3://$STORAGE_BUCKET/deploy/backup/" "$DIR/"
chmod 755 "$DIR"/*.sh
install -m 644 "$DIR/showbug-backup.service" "$DIR/showbug-backup.timer" /etc/systemd/system/

install -d -m 700 /etc/showbug
(
  umask 077
  cat >/etc/showbug/backup.env <<VARS
AWS_DEFAULT_REGION=$REGION
BACKUP_BUCKET=$BACKUP_BUCKET
BACKUP_KMS_KEY_ID=$KMS_KEY
VARS
)

systemctl daemon-reload
systemctl enable --now showbug-backup.timer
systemctl list-timers showbug-backup.timer --no-pager
echo "installed. First run now: systemctl start showbug-backup.service; then: journalctl -u showbug-backup.service -n 50 --no-pager"
