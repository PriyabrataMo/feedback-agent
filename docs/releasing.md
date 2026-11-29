# Builds and deploys

Every merge to `main` becomes a numbered **build**, and builds are what gets deployed. A build is a complete snapshot of the app from one commit: the API image and the web image, made once and run unchanged in every environment it is allowed into. Deploys run in GitHub Actions and land on the one AWS machine described in [deploy.md](deploy.md). Each deploy job assumes the role of its environment (`showbug-github-deploy-dev`, `-preprod` or `-prod`) with short-lived OIDC credentials.

| You do | What runs | Lands on |
|---|---|---|
| Merge a PR to `main` | **Build**: CI, then build N (both images, tag `build-N`). Then **Deploy**: build N to dev, unless dev already runs a newer build | dev.showbugai.com |
| Run **Deploy** by hand | the build you type, to the environment you pick, both components or one | dev, preprod or prod |
| Run **Build** by hand on a branch | a **branch build** (only dev may run it) | nothing until you deploy it |

Preprod and prod are only ever deployed by hand. Red CI on `main` makes no build; gaps in the numbers are normal.

## Build numbers

`N` is the run number of the Build workflow (plus the repository variable `BUILD_OFFSET`, 0 if unset). It only goes up. The run is named `Build N (abc1234)`, the commit gets the git tag `build-N`, and the images report it: `GET https://<api>/healthz` and `GET https://<web>/api/version` answer `{"build": N, "commit": "..."}`.

```sh
scripts/builds.sh list            # number, commit, branch, date, which environments it passed, and the PR title
scripts/builds.sh current prod    # what prod runs now: api=12 web=11
```

In the bucket a build is `builds/<N>/api.tar.gz`, `web.tar.gz` and `manifest.json` (commit, branch, PR title, author, checksums). A build without `manifest.json` does not exist. After an environment's smoke check passes, the deploy writes `builds/<N>/passed/<env>-api` and `-web` and updates `environments/<env>.json` (what runs now per component, and the last 20 deploys). Builds expire with the bucket's lifecycle rule.

## Deploy by hand

Actions → **Deploy** → **Run workflow** (from `main`):

- `environment`: dev, preprod or prod.
- `build`: the number. Empty means the newest `main` build for dev and preprod, and for prod the newest build that passed preprod.
- `components`: `both` (default), `api` or `web`. The other component keeps the build it runs (and restarts on it, so it reads the current secret). The summary and `environments/<env>.json` record each component's build, e.g. `api=12 web=11`.
- `force`: see below.

```sh
gh workflow run deploy.yml -f environment=preprod -f build=42
gh workflow run deploy.yml -f environment=prod -f build=42 -f components=api
```

The rules, checked before anything is deployed (`scripts/builds.sh check`, the same for local deploys):

- **Promotion**: prod takes a component of a build only if that component passed preprod's smoke check.
- Preprod and prod refuse **branch builds**.
- `force` overrides both. The run name says FORCED and the summary records who forced it and what the check said.

The deploy machinery (`infra/aws/server/deploy.sh`, the Caddyfile, these scripts) always comes from `main` as it is when you deploy, never from the build. Builds hold app images only.

Every deploy ends with a smoke check: `https://<web>/login`, `https://<web>/api/version`, `https://<api>/healthz` and `https://<api>/readyz` (which asks MongoDB) must answer 200, and each component deployed must report the build number asked for. Each URL is retried for up to two minutes.

## Roll back

Deploy the older build: Run workflow → `environment` → the build number to go back to (`scripts/builds.sh list`, or the Before row of the bad deploy's summary). The workflow warns that it is a rollback and links here; it is not refused. A build that passed preprod once still counts as passed.

A rollback moves code only, and with today's machinery from `main`. Migrations are forward-only: the old build runs on the schema the newer one migrated (see below). If the bad build ran a migration the old one cannot live with, fix forward or restore a backup ([deploy.md](deploy.md)).

When a deploy fails after its new containers took over, `deploy.sh` already starts the previous images again by itself (`showbug-api:<env>-prev`, the same for the web); nothing to do but read the run.

**After migration `0007_connections`, roll forward once the new build has served traffic.** Going back to a build from before it is safe only in its first minutes. The old build reads each Linear and GitHub destination's own credentials, but the new build keeps a refreshed Linear OAuth token on the connection only, and Linear spends the old refresh token when it hands out a new one: after the first refresh the old build's copy is dead, and every migrated Linear OAuth destination would have to be connected again by hand. A destination the new build created has no credentials of its own, so the old build sends it nothing. The other way round, a destination the old build creates after the backfill has no connection until `python -m app.cli adopt-connections` runs ([integrations.md](integrations.md)).

## Migrations are expand-then-contract

A deploy migrates the database with the new image first, while the running version still serves, and only then switches over (`infra/aws/server/deploy.sh`). If the new containers never answer `/readyz`, nothing that runs was touched; if something fails after the switch, the script starts the previous image again by itself (kept as `showbug-api:<env>-prev`, and the same for the web). Rolling back by hand does the same. Either way **the previous build runs on the schema the new one migrated**, so a migration must leave the build before it working.

- **Expand** in one build: add a collection, field or index as optional, make the code write it, backfill old rows.
- **Contract** in a later build, once nothing that can still run reads the old shape: make the field required or tighten a `$jsonSchema` validator, then drop the old field, collection or index.
- A validator that starts requiring a field fails the previous build's writes at once, so it never ships in the build that first writes the field. A rename is an expand (add the new field, write both, backfill), a switch of the reads, and a contract (drop the old one), each in its own build.
- Take a backup before a migration that is not purely additive (`bun run backup:mongo -- --db showbug_app`, see [deploy.md](deploy.md)) and say so in the PR.
- The automatic rollback moves code only: a migration is never undone.

## When something fails

- **Build failed**: nothing was deployed. A re-run of a build that uploaded no `manifest.json` replaces its partial upload; a build whose manifest exists is never overwritten.
- **Deploy refused**: the first step says why (not passed preprod, branch build, no such build). Deploy preprod first, or tick `force` if you mean it.
- **Smoke check failed**: no passed marker is written, so prod will not accept that build. Deploy a good build, or fix forward.
- **Dev did not update after a merge**: the Deploy run says whether dev already ran a newer build.

## Local deploys

`AWS_PROFILE=personal3 scripts/deploy-api-aws.sh <env> <build> [both|api|web] [--force]` ([deploy.md](deploy.md)). It runs the same check, but writes no passed marker and no `environments/<env>.json`: only the workflow's smoke check does that.

## Setup (done once)

- AWS: the `showbug-github-deploy` stack (`infra/aws/github-deploy.cfn.yaml`) creates the OIDC provider, one deploy role per environment and the fixed SSM document `showbug-deploy` that `scripts/deploy-api-aws.sh` sends. The build role and the read access to `builds/*` are described with the Build workflow.
- GitHub: environments `dev`, `preprod` and `prod` (deployment branches for `prod`: `main` only; the old `v*` tag rule can go); repository variables `AWS_DEPLOY_ROLE_ARN_DEV`, `_PREPROD`, `_PROD`, `AWS_REGION` and optionally `BUILD_OFFSET`; squash merging only, with the PR title as the commit subject; the **PR title** and CI checks required on `main`.
- Old `v*` tags and GitHub Releases stay as history. Nothing creates new ones.
