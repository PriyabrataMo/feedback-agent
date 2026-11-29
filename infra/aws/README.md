# AWS storage stack

`storage.cfn.yaml` creates the bucket the API writes session recordings and event logs to, and the IAM user the API runs as. Region, bucket name and retention are yours to choose; nothing here is shared with other accounts.

| Resource | What it is |
|---|---|
| `Bucket` | Private. Block Public Access (all four settings), ACLs disabled (`BucketOwnerEnforced`), SSE-S3 by default (SSE-KMS with `KmsKeyArn`), versioning off by default. Not deleted with the stack (`DeletionPolicy: Retain`). |
| `BucketPolicy` | Denies every request that is not TLS (`aws:SecureTransport=false`). |
| lifecycle | Deletes objects `RetentionDays` after they were written, and objects under `builds/` (bucket root, not `<KeyPrefix>/`) after `BuildRetentionDays`; aborts incomplete multipart uploads after 1 day; removes old versions and delete markers when versioning is on. |
| CORS | Up to two rules. `PUT` from `CorsAllowedOrigins`, because the SDK uploads recordings from the customer's page straight to the bucket. `GET` and `HEAD` from `PlaybackOrigins` (the dashboard's origins), only for the signed links the API hands out when `PLAYBACK_DIRECT` is on; with the parameter empty there is no `GET` rule and the dashboard reads recordings through the API. |
| `ApiUser` + `ApiPolicy` | IAM user with no password and **no access key**. The policy allows `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` on `<bucket>/<KeyPrefix>/*`, and `s3:ListBucket` only with an `s3:prefix` of `<KeyPrefix>/*`. With `KmsKeyArn` it also allows `kms:GenerateDataKey` and `kms:Decrypt` on that key. |

## Parameters

| Parameter | Default | Notes |
|---|---|---|
| `BucketName` | empty | Empty lets CloudFormation generate a unique name. Fixed names can already be taken. |
| `KeyPrefix` | `showbug` | One path segment. Must equal `S3_KEY_PREFIX` on the API. |
| `RetentionDays` | `400` | The backstop behind the API's own retention (up to 90 days per organisation, at most 365 set by an operator). Must be longer than that maximum, see "Retention and deletion". |
| `BuildRetentionDays` | `60` | Minimum 7. Deletes CI's numbered builds (`builds/<N>/`, written by `scripts/build-images.sh` and `scripts/builds.sh`) this many days after upload. An expired build can no longer be deployed or rolled back to, so keep it longer than the oldest build you might redeploy. |
| `EnableVersioning` | `false` | Turn on only if you want protection against a buggy delete. |
| `NoncurrentVersionDays` | `1` | Only used when versioning is on. |
| `KmsKeyArn` | empty | Key ARN (not an alias) in the bucket's region. Not exercised by the author. |
| `CorsAllowedOrigins` | empty | Comma separated, no spaces, no trailing slash. Empty means no browser can upload. |
| `PlaybackOrigins` | empty | The dashboard's origins, comma separated, for the `GET` rule. Set it before turning `PLAYBACK_DIRECT` on, or the replay fails in the browser. |

No parameter is a secret. Never put a key or token in one.

## Deploy

Run from the repo root with an AWS profile that may create S3 buckets and IAM users. Add `--no-execute-changeset` to review the change set without applying it.

```sh
aws cloudformation deploy \
  --region <AWS_REGION> \
  --stack-name <STACK_NAME> \
  --template-file infra/aws/storage.cfn.yaml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    KeyPrefix=showbug \
    RetentionDays=<DAYS> \
    CorsAllowedOrigins=<ORIGIN_1>,<ORIGIN_2>
```

One stack is one environment: it has its own bucket and its own IAM user. For pre-production and production, run the command twice with different `--stack-name` values (for example `showbug-storage-preprod` and `showbug-storage-prod`) and keep each stack's outputs and access key apart. Local development uses `STORAGE_BACKEND=local` and needs no stack.

`<AWS_REGION>` becomes the bucket's region. Pick the region the API machine is in (`docs/deploy.md`). `CorsAllowedOrigins` is the list of page origins (scheme, host and port, no path) that embed the widget: each design partner's app origin, staging and production, plus the origin of whatever page you smoke-test from (`http://localhost:3000` while you test from your own machine against the deployed API; remove it when you stop). The `/demo` page exists only on a local dev server and returns 404 on Vercel, so it is not a production origin. Re-run the same command with the full list to add an origin; it is idempotent.

Read the outputs:

```sh
aws cloudformation describe-stacks --region <AWS_REGION> --stack-name <STACK_NAME> \
  --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output text
```

## Create the access key

The template creates the user but never a key, so the secret does not pass through CloudFormation.

1. AWS console, IAM, Users, the `UserName` output, Security credentials, Access keys, Create access key.
2. Use case: "Application running outside AWS".
3. Copy the secret now; it is shown once. Store both values only in the API's secret store (Secrets Manager) and in your own secrets file outside the repo (`docs/setup-checklist.md`, step 1), never in git, a ticket or a chat.

To rotate: create the second key (a user may hold two), update the API's secrets, confirm uploads still work, then delete the old key in the console.

## Wire it to the API

| Source | API setting |
|---|---|
| (fixed) | `STORAGE_BACKEND=s3` |
| output `BucketName` | `S3_BUCKET` |
| output `BucketRegion` | `S3_REGION` |
| output `KeyPrefix` | `S3_KEY_PREFIX` |
| the access key you created | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (boto3's default credential chain; not in `Settings`) |
| leave unset | `S3_ENDPOINT_URL` (only for MinIO, R2, localstack) |

`S3_KEY_PREFIX` has no default in the code (`apps/api/app/config.py`): unset means an empty prefix, and this policy denies every key outside `<KeyPrefix>/`, so the first upload would fail with `AccessDenied`. `scripts/env_check.py` warns about it (row `S3_KEY_PREFIX`), so set it explicitly to the `KeyPrefix` output.

`S3_REGION` must be the bucket's region: the API signs presigned URLs with it, and a wrong region makes them fail in the browser. Where the API's environment lives is described in `docs/deploy.md`. Do not point local development at this bucket; local development uses `STORAGE_BACKEND=local`.

## Key layout and tenant isolation

Every object is written at:

```
<S3_KEY_PREFIX>/<org_id>/<project_id>/<session_id>/media/<seq:06d>.webm      (or .mp4)
<S3_KEY_PREFIX>/<org_id>/<project_id>/<session_id>/events/<seq:06d>.ndjson
```

That is the shape `apps/api/app/tenancy/storage.py` builds and checks. The connection probe also writes and deletes `<S3_KEY_PREFIX>/_probe/...`; the policy allows it.

Status on 2026-10-25: the routes the API serves today (`apps/api/app/routes/sdk.py`) do not use `TenantStorage` yet. They write `<S3_KEY_PREFIX>/<project_id>/<session_id>/...`, with no org segment, so until they move over, deleting `<S3_KEY_PREFIX>/<org_id>/` removes nothing of what they wrote. The IAM policy covers both shapes, because both sit under `<S3_KEY_PREFIX>/`.

**One IAM policy cannot separate tenants.** A policy is written at deploy time, tenants are created at runtime, and the API signs every request with the same user. That user can read and write every tenant's objects under `<KeyPrefix>/`. Isolation is enforced in the API: it builds each key from validated ids, refuses any key or listing prefix outside the caller's org and project, and hands the browser a presigned URL for one exact key (PUT URLs live 300 s). Anyone who obtains the API's access key can read every tenant's recordings, so treat that key like the database credentials. A customer who needs a boundary that does not depend on our code uses their own bucket (BYOB, `docs/s3-storage.md`).

## Retention and deletion

- The lifecycle rule is bucket-wide and is the backstop. The retention that is promised is the organisation's (`orgs.retention_days`: 10, 15, 30, 45, 60 or 90 days, default 90; up to 365 only through the operator's `set-retention`), and the worker enforces it: a daily `expire` job deletes each session older than that, its objects first and then its rows (`docs/tenancy.md`, "Retention"). `RetentionDays` must be longer than the longest retention an organisation may have, or the bucket deletes a recording the dashboard still lists. `400` covers the 365-day maximum.
- It covers S3 only. Sessions, transcripts and tickets in MongoDB do not expire. Tickets already created in Linear or at a webhook are unaffected by objects expiring.
- S3 rounds the expiry time up to the next midnight UTC and removes objects asynchronously, so an object can outlive `RetentionDays` by a day or more.
- `delete-org` deletes objects under `<KeyPrefix>/<org_id>/` with `DeleteObject`. With versioning on, that only adds delete markers; the old versions go after `NoncurrentVersionDays` (plus up to a day). The policy has no `s3:DeleteObjectVersion`, on purpose.

## Check it (needs the real key; the author could not run these)

Put the new key in a profile (`aws configure --profile <PROFILE>`; one profile per stack), then:

```sh
B=<BucketName>; R=<AWS_REGION>; P=<KeyPrefix>; E="--profile <PROFILE> --region $R"
echo hi > /tmp/hi.txt
aws s3api put-object    $E --bucket $B --key $P/_check/hi.txt --body /tmp/hi.txt   # succeeds
aws s3api get-object    $E --bucket $B --key $P/_check/hi.txt /tmp/hi.out          # succeeds
aws s3api list-objects-v2 $E --bucket $B --prefix $P/_check/                       # lists hi.txt
aws s3api put-object    $E --bucket $B --key other/hi.txt --body /tmp/hi.txt       # AccessDenied
aws s3api list-objects-v2 $E --bucket $B                                           # AccessDenied (no prefix)
aws s3api head-object   $E --bucket $B --key $P/_check/missing.txt                 # expect 404
aws s3api delete-object $E --bucket $B --key $P/_check/hi.txt                      # succeeds
```

The `head-object` line tests a known S3 behaviour: a missing key answers 404 only when the caller also holds `s3:ListBucket`, and this policy grants that only under a prefix condition. If it answers 403, a read of a key that does not exist raises instead of returning "missing". The API today only reads keys it just listed or wrote, so nothing breaks, but code that probes for a maybe-missing key would. The fix is to drop the `Condition` on `ListUnderPrefix` (the API still only lists with its prefix).

CORS, from a machine that is not special (no credentials needed, S3 answers preflight itself):

```sh
curl -si -X OPTIONS "https://$B.s3.$R.amazonaws.com/$P/x" \
  -H "Origin: <ORIGIN_1>" -H "Access-Control-Request-Method: PUT" \
  -H "Access-Control-Request-Headers: content-type" | grep -i -E '^HTTP|^access-control'
```

Expect `200` and `access-control-allow-origin: <ORIGIN_1>`. For `us-east-1` the host is `$B.s3.amazonaws.com` (no region part). A `403` means S3 has no CORS rule for that origin: it is missing from `CorsAllowedOrigins`, or the list is empty.

## Teardown

1. Delete the user's access key in the console. `delete-stack` fails on the user while a key created outside the stack is still attached.
2. `aws cloudformation delete-stack --region <AWS_REGION> --stack-name <STACK_NAME>`. This removes the user, the policies and the bucket policy, and leaves the bucket and its data in place. The lifecycle rule stays with the bucket and still expires objects.
3. To remove the data as well:

```sh
aws s3 rm s3://<BucketName> --recursive --region <AWS_REGION>     # with versioning on, delete versions and markers too
aws s3api delete-bucket --bucket <BucketName> --region <AWS_REGION>
```

## Status

`uvx cfn-lint infra/aws/storage.cfn.yaml` (cfn-lint 1.58.0) reports nothing. The stack has not been deployed, and no AWS call was made while writing it. Untested until you deploy: the IAM policy against real S3, the 404 behaviour above, the KMS path, and CORS in a real browser.
