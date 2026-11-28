# Reliability runbook: backups, alarms, uptime

**Nothing in this file has been applied.** The templates and scripts were written without AWS access. `cfn-lint`, `shellcheck`, `actionlint` and runs against a throwaway MongoDB and an S3 emulator show that they are well formed and do what they say; they do not show that AWS accepts them or that the IAM policies grant exactly what is needed. [What is not done](#8-what-is-not-done) says what is untested.

Every command below runs from the repository root with an administrator profile.

```sh
export AWS_PROFILE=personal3 AWS_REGION=ap-south-1; unset AWS_DEFAULT_PROFILE
# The box is found by tag. The account also holds another project's instance: never pick one by eye.
INSTANCE=$(aws ec2 describe-instances --filters Name=tag:Name,Values=showbug-api Name=instance-state-name,Values=running \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)
out() { aws cloudformation describe-stacks --stack-name "$1" --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text; }
```

A shell on the box (no SSH exists) is `aws ssm start-session --target "$INSTANCE"`; it needs the Session Manager plugin (`brew install --cask session-manager-plugin`).

## 1. What exists, and what it costs

| Piece | Files | About, per month |
|---|---|---|
| Backup bucket (versioned, own KMS key, 30 dailies and 12 monthlies) and two IAM policies | `infra/aws/backup.cfn.yaml` | KMS key $1.00; storage in cents |
| The backup job: an hourly systemd timer on the box | `scripts/backup-nightly.sh`, `infra/aws/server/showbug-backup.{service,timer}`, `install-backup.sh` | $0.70: the secret `showbug/prod/backup` $0.40, the backup-age metric $0.30 |
| Restore drill (laptop or CI) | `scripts/restore-drill.sh` | $0 |
| SNS topic, 7 alarms, a cost budget, a CloudTrail trail | `infra/aws/monitoring.cfn.yaml` | alarms $0.70; the trail $0 (the first copy of management events is free) plus cents of S3 |
| CloudWatch agent: memory and disk | `infra/aws/server/cloudwatch-agent.json` | 3 metrics, $0.90 |
| Uptime and certificate checks for six URLs | `scripts/check-endpoints.sh`, `.github/workflows/uptime.yml` | $0 on a public repository |

About $3 to $4 a month at list prices, before any free tier (prices from memory: check the pricing pages). On a private repository the uptime workflow bills about 4,300 minutes a month (each run rounds up to a minute), over the 2,000 free: change the cron or use an external monitor then.

**Disk.** With no `mongodump` on the box, the backup runs from a pinned container image (`mongo:8.0.38`, about 1.2 GB, pulled on the first run). The root volume is 12 GB. `install-backup.sh` refuses to install below 3 GB free; grow the volume (the architecture review suggests 20 GB, about $0.75 a month) or put `mongodump` on the host, which the script uses first when it finds one.

## 2. Apply order

Each step is safe to repeat. Run a `deploy` with `--no-execute-changeset` first, read the change set in the console, then run it again without that flag.

**1. Backup stack, then let the box write to it.**

```sh
aws cloudformation deploy --stack-name showbug-backup --template-file infra/aws/backup.cfn.yaml \
  --capabilities CAPABILITY_IAM --no-execute-changeset
BACKUP_BUCKET=$(out showbug-backup BucketName); KEY_ARN=$(out showbug-backup KeyArn)
aws iam attach-role-policy --role-name showbug-api-ec2 --policy-arn "$(out showbug-backup WritePolicyArn)"
# The role must already read secrets under showbug/prod/*; check the inline policy before relying on it:
aws iam get-role-policy --role-name showbug-api-ec2 --policy-name showbug-secret-and-bundle --query PolicyDocument
```

**2. Two Atlas users and the secret.** In Atlas, Database Access: `showbug-backup` with the built-in role **read** on `showbug_app` and on `showbug` and nothing else; `showbug-drill` with **readWrite** on `showbug_restore_check` only. Put each connection string in a file outside the repository (percent-encode special characters in the password), then create the secret from the first one, so the value never appears on a command line:

```sh
mkdir -p ~/secrets/showbug && chmod 700 ~/secrets/showbug
# prod-backup.env and drill.env, one line each:  MONGODB_URI=mongodb+srv://<user>:<password>@<cluster-host>/
chmod 600 ~/secrets/showbug/*.env
( set -a; . ~/secrets/showbug/prod-backup.env
  jq -n '{MONGODB_URI: env.MONGODB_URI}' | aws secretsmanager create-secret --name showbug/prod/backup --secret-string file:///dev/stdin )
```

**3. Install the job on the box.** The files go to the storage bucket's `deploy/backup/` (the instance role may read `deploy/*`), then an SSM command runs the installer from there:

```sh
STORAGE_BUCKET=$(out showbug-storage BucketName)
for f in scripts/backup-nightly.sh scripts/backup-mongo.sh infra/aws/server/showbug-backup.service \
         infra/aws/server/showbug-backup.timer infra/aws/server/install-backup.sh; do
  aws s3 cp --only-show-errors "$f" "s3://$STORAGE_BUCKET/deploy/backup/"
done
aws ssm send-command --instance-ids "$INSTANCE" --document-name AWS-RunShellScript --comment "install showbug backup" \
  --parameters "commands=aws s3 cp s3://$STORAGE_BUCKET/deploy/backup/install-backup.sh - | bash -s -- $STORAGE_BUCKET $BACKUP_BUCKET $KEY_ARN" \
  --query Command.CommandId --output text
# the result: aws ssm get-command-invocation --command-id <that id> --instance-id "$INSTANCE" --query '[Status,StandardOutputContent,StandardErrorContent]' --output text
```

A changed script is installed the same way: upload again, run the same command. (The storage bucket's lifecycle rule has no prefix, so files under `deploy/` do expire; the installed copies on the box are what run, and a later re-install needs a fresh upload first.)

**4. First backup, now rather than at the next hour.** It pulls the tools image first, which takes a few minutes.

```sh
aws ssm send-command --instance-ids "$INSTANCE" --document-name AWS-RunShellScript \
  --parameters 'commands=systemctl start showbug-backup.service; journalctl -u showbug-backup.service -n 60 --no-pager' --query Command.CommandId --output text
aws s3 ls "s3://$BACKUP_BUCKET/daily/" --recursive          # one archive for showbug_app, one for showbug
```

**5. CloudWatch agent (memory and disk), without SSH.** The agent's settings live in Parameter Store; SSM installs the agent and tells it to read them.

```sh
aws iam attach-role-policy --role-name showbug-api-ec2 --policy-arn arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy
aws ssm put-parameter --name AmazonCloudWatch-showbug --type String --overwrite --value file://infra/aws/server/cloudwatch-agent.json
aws ssm send-command --instance-ids "$INSTANCE" --document-name AWS-ConfigureAWSPackage --parameters action=Install,name=AmazonCloudWatchAgent
aws ssm send-command --instance-ids "$INSTANCE" --document-name AmazonCloudWatch-ManageAgent \
  --parameters action=configure,mode=ec2,optionalConfigurationSource=ssm,optionalConfigurationLocation=AmazonCloudWatch-showbug,optionalRestart=yes
# after about 5 minutes both metrics exist:
aws cloudwatch list-metrics --namespace CWAgent --dimensions Name=InstanceId,Value="$INSTANCE" --query 'Metrics[].MetricName' --output text
```

**6. Monitoring stack, after steps 4 and 5.** Missing data counts as breaching for the agent and backup alarms, so a stack created before their first readings opens with alarms in ALARM.

```sh
aws cloudformation deploy --stack-name showbug-monitoring --template-file infra/aws/monitoring.cfn.yaml \
  --parameter-overrides InstanceId="$INSTANCE" AlertEmail=<you@example.com> MonthlyBudgetUsd=30 --no-execute-changeset
# then again without the flag, and click the link in the confirmation email SNS sends (nothing is delivered before that)
```

**7. Restore drill, the same day.** Add this machine's address to the Atlas access list for the length of it.

```sh
BACKUP_BUCKET=$BACKUP_BUCKET bash scripts/restore-drill.sh --dry-run
BACKUP_BUCKET=$BACKUP_BUCKET bash scripts/restore-drill.sh
```

**8. Uptime workflow.** It starts on its own once merged to the default branch; run it once by hand (Actions, Uptime, Run workflow). To be told somewhere besides email: `gh secret set UPTIME_WEBHOOK_URL` (it prompts; the value is never an argument).

**9. Offline copy of the prod `SECRETS_KEY`.** Without it a restored database's sealed Linear, GitHub and webhook credentials cannot be read. It exists only in Secrets Manager: console, Secrets Manager, `showbug/prod/api`, Retrieve secret value; paste `SECRETS_KEY` into the password manager, and again after every rotation. Never into a chat or a ticket.

## 3. Backups

**How it runs.** `showbug-backup.timer` starts `backup-nightly.sh` every hour. For each of `showbug_app` and the prod waitlist `showbug` it looks at the newest archive in the bucket and backs up only when that is over 23 hours old. So there is one archive a day at a steady hour, a failed night is retried within the hour, and every run ends by publishing `Showbug/Backup NewestBackupAgeHours`: the age of the oldest of the two newest archives. The alarm reads that number. (An alarm cannot look back 26 hours, so an absence would not be detectable.)

A backup is: `backup-mongo.sh` dump (it refuses a dump with no collections), refused if under 50 percent of the previous archive, uploaded with SSE-KMS to `daily/<db>/` and, the first time in a month, to `monthly/<db>/`, then listed back and checked for size. The Mongo URI comes from Secrets Manager into the environment of the one dump command; the job's role can add archives and nothing else (no read, no delete). Retention is 30 dailies and 12 monthlies; an expired or deleted archive stays recoverable 7 more days (versioning).

**Check last night's.**

```sh
aws cloudwatch describe-alarms --alarm-names showbug-backup-stale --query 'MetricAlarms[0].StateValue' --output text   # OK
aws s3 ls "s3://$BACKUP_BUCKET/daily/showbug_app/" | tail -3
# on the box:
systemctl list-timers showbug-backup.timer; systemctl status showbug-backup.service --no-pager
journalctl -u showbug-backup.service -n 100 --no-pager; cat /var/lib/showbug/backup/last-success-*
```

**When it fails**, the journal says why. The usual causes: the Atlas access list no longer has the box; the backup user's password changed (update the secret); the disk is full; the image pull failed. One is deliberate: an archive under 50 percent of the previous one is not uploaded and stays in `/var/lib/showbug/backup/staging`. After a retention run, an organisation deletion or any bulk delete the database really is smaller. Look at it first, then accept the smaller archive once:

```sh
set -a; . /etc/showbug/backup.env; set +a; BACKUP_ALLOW_SHRINK=1 /opt/showbug/backup/backup-nightly.sh
```

**Restore production** (an administrator Atlas user: the app's own users cannot restore). You lose what was written since the archive, up to about 24 hours.

```sh
# on the box: docker stop api-prod worker-prod          (nothing may write during a restore)
aws s3 ls "s3://$BACKUP_BUCKET/daily/showbug_app/"                      # pick an archive, normally the newest
aws s3 cp "s3://$BACKUP_BUCKET/daily/showbug_app/<archive>" backups/
( set -a; . ~/secrets/showbug/atlas-admin.env; CONFIRM_DB=showbug_app bash scripts/restore-mongo.sh backups/<archive> --drop --yes )
# on the box: docker start api-prod worker-prod; then: bash scripts/check-endpoints.sh
```

**The drill** (`scripts/restore-drill.sh`, `--help` has the options) restores the newest archive into `showbug_restore_check`, compares it with the live database (collections, indexes, validators, counts), prints the seconds each step took, and empties the scratch database again. Counts may differ legitimately; anything else fails it. Run it the week backups start and every quarter, and write the result down:

| Date | Archive | Download + restore (the RTO to quote) | Result |
|---|---|---|---|
| | | | |

**Limits.** The backups live in the same AWS account and region as everything else. The account closes when its credits end on 2027-04-30 unless it is upgraded, and the backups go with it: until then, keep a copy elsewhere (`aws s3 sync "s3://$BACKUP_BUCKET/monthly/" ~/showbug-backups/monthly/`, onto an encrypted disk). Dev and preprod are not backed up: add them to `BACKUP_DBS` in `/etc/showbug/backup.env` and give the backup user `read` on them. S3 Object Lock is not used.

## 4. Alarms

Everything goes to the `showbug-alerts` topic by email; an OK email follows when an alarm clears. The two EC2 alarms also act.

| Alarm | It means | First look, on the box |
|---|---|---|
| `showbug-ec2-system-status` | AWS's hardware under the box is failing. The alarm recovers the instance (same id, Elastic IP and volume; it restarts, and Docker brings the containers back). | `uptime; docker ps --format '{{.Names}} {{.Status}}'`, then `bash scripts/check-endpoints.sh` from your machine |
| `showbug-ec2-instance-status` | The OS has not answered for 10 minutes; the alarm reboots it. Memory exhaustion is the likely cause. | `dmesg \| grep -i -E 'out of memory\|oom'; free -m; docker stats --no-stream` |
| `showbug-disk-high` | Root volume over 80 percent. Docker images and container logs are the usual cause. | `df -h /; docker system df; journalctl --disk-usage; du -sh /var/lib/docker/containers/*/*-json.log \| sort -h \| tail -3`. Free space with `docker image prune -f` and `journalctl --vacuum-size=200M`; the lasting fix is a bigger volume |
| `showbug-memory-high` | Memory over 90 percent for 15 minutes. The three environments' container limits add up to more than the box has. | `free -m; docker stats --no-stream --format '{{.Name}} {{.MemUsage}}'` |
| `showbug-cpu-credits-low` | The CPU credit balance is under 20. In standard credit mode the box is about to be throttled to its 20 percent baseline; in unlimited mode (the t4g default) it is about to start borrowing. | `aws ec2 describe-instance-credit-specifications --instance-ids "$INSTANCE"`; on the box `top -bn1 \| head -15` (a `docker build` on the box burns credits) |
| `showbug-cpu-surplus-credits` | Unlimited mode only: borrowed credits outstanding for 15 minutes. Credits it cannot earn back within 24 hours are billed. | as above; the choices are a quieter box, a bigger instance, or `aws ec2 modify-instance-credit-specification` to standard (throttled, not billed) |
| `showbug-backup-stale` | The newest backup of some database is over 26 hours old, or the job stopped reporting (the box is down). | section 3: the journal of `showbug-backup.service` |

The memory and disk alarms read the CloudWatch agent. If the agent stops, they alarm too: no data counts as breaching. A budget email (80 and 100 percent of actual spend, 100 percent forecast) is not an alarm: look in the console under Billing, Cost Explorer. The budget ignores credits, so it fires on real usage while credits are paying.

## 5. CloudTrail

One multi-region trail, `showbug-trail`, writes management events (who changed what in the account) to its own private, encrypted bucket, with log file validation on, for 365 days. The first copy of management events costs nothing.

```sh
aws cloudtrail get-trail-status --name showbug-trail --query '[IsLogging,LatestDeliveryTime,LatestDeliveryError]' --output text
aws cloudtrail lookup-events --max-results 10 --query 'Events[].[EventTime,EventName,Username]' --output text    # last 90 days, free, no trail needed
aws cloudtrail validate-logs --trail-arn "$(aws cloudtrail get-trail --name showbug-trail --query Trail.TrailARN --output text)" --start-time <YYYY-MM-DDT00:00:00Z>
```

Nothing alerts on a trail event yet (a root sign-in, an IAM change): that needs CloudWatch Logs and metric filters, which cost money and are not built.

## 6. Uptime checks

`scripts/check-endpoints.sh` asks the six public URLs: `https://{dev-api,preprod-api,api}.showbugai.com/readyz` must answer 200 with `"ok":true`, and `https://{dev,preprod,app}.showbugai.com/login` must answer 200. Each HTTPS certificate must have 14 days or more left (Caddy renews at 30; under 14 means renewal has been failing for two weeks). Run it by hand any time: `bash scripts/check-endpoints.sh`. It takes a list of `URL|REGEX` to check something else, which is how it was tested against local servers.

`.github/workflows/uptime.yml` runs it every 10 minutes. A failed run emails the person who last edited the cron line, and posts to a Slack-style webhook if the repository secret `UPTIME_WEBHOOK_URL` exists. **It is a safety net, not a monitor.** GitHub's scheduler can start a run many minutes late under load, runs only from the default branch, and pauses a public repository's schedules after 60 days without activity. A dedicated external monitor (UptimeRobot, Better Stack and similar have free tiers with 1 to 5 minute checks and phone alerts) is the stronger choice and takes ten minutes to set up against the same six URLs. Route 53 health checks are the in-AWS alternative: roughly $0.50 per endpoint a month for the basic check and $2 to $3 with HTTPS and string matching (from memory: check the pricing page), so $12 to $18 for six, with their alarms in us-east-1. They are not templated.

## 7. TO APPLY (user)

In this order, each with its command in section 2:

- [ ] 1. Deploy `showbug-backup` (review the change set first), attach `WritePolicyArn` to `showbug-api-ec2`, and confirm that role's inline policy reads `showbug/prod/*`.
- [ ] 2. Create the Atlas users `showbug-backup` (read on `showbug_app` and `showbug`) and `showbug-drill` (readWrite on `showbug_restore_check`); write `~/secrets/showbug/{prod-backup,drill}.env`; create the secret `showbug/prod/backup`.
- [ ] 3. Upload the five files to `deploy/backup/` and run the installer over SSM.
- [ ] 4. `systemctl start showbug-backup.service` over SSM; confirm two archives under `daily/`.
- [ ] 5. Attach `CloudWatchAgentServerPolicy`, store the agent configuration, install and configure the agent over SSM; confirm `mem_used_percent` and `disk_used_percent` in `CWAgent`.
- [ ] 6. Deploy `showbug-monitoring` with `InstanceId`, `AlertEmail` and a budget; click the SNS confirmation email.
- [ ] 7. Run `scripts/restore-drill.sh --dry-run`, then the real drill; write the timing in the table in section 3.
- [ ] 8. Merge the uptime workflow, run it once by hand, optionally set `UPTIME_WEBHOOK_URL`.
- [ ] 9. Copy the prod `SECRETS_KEY` into the password manager.
- [ ] 10. Pick an external uptime monitor (section 6) and set it up.

## 8. What is not done

- **Nothing is applied.** No stack, policy, secret, alarm, timer or workflow exists yet.
- **The templates were only linted** (cfn-lint 1.61.0, clean). Never deployed, so unproven: that the IAM policies grant exactly what the job needs (the emulator does not enforce them), the KMS key policy and SSE-KMS with the bucket key, the lifecycle rules, the CloudTrail bucket policy, the budget's exclusion of credits, the EC2 recover and reboot actions, SNS delivery, and that the agent's rolled-up disk metric carries the `InstanceId` dimension the alarm reads.
- **The backup job and the drill ran against** a local MongoDB (the real `mongodump` and `mongorestore` 100.20.1 from the pinned image) and an S3, Secrets Manager and CloudWatch emulator, on macOS and in an Amazon Linux 2023 container; the installer and the two unit files were run there too. **Not tested:** Atlas (`mongodb+srv`, TLS, the access list, whether `read` and `readWrite` are enough), real S3 and KMS, the timer firing under a real systemd, the Docker image on the arm64 box, the 300 MB memory limit on a large database.
- **The workflow** passed `actionlint` and its webhook step ran against a local listener; it has never run on GitHub. `check-endpoints.sh` passed against the six real URLs (certificates had 89 days left) and against local servers for every failure it reports, on macOS and Linux.
- **Not built:** backup copies outside this account and region, Object Lock, dev and preprod backups, alerts on CloudTrail events, Route 53 health checks, an on-call rota.
