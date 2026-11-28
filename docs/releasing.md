# Releasing and deploying

Deploys run in GitHub Actions (`.github/workflows/deploy.yml`) and land on the one AWS machine described in [deploy.md](deploy.md). The runner assumes the `showbug-github-deploy` role with short-lived OIDC credentials: no AWS keys are stored in GitHub.

Releases are automatic. Merging a pull request to `main` deploys dev and preprod. If the merge holds a `feat`, `fix` or `perf` change (or a breaking one), [semantic-release](https://semantic-release.gitbook.io) tags it `vX.Y.Z`, publishes a GitHub Release and deploys that tag to prod, all in the same run.

| You do | What runs | Lands on |
|---|---|---|
| Merge a PR to `main` | CI, deploy `dev`, deploy `preprod` (only if dev deployed and passed its smoke check), then **release**: with something to release it tags `vX.Y.Z`, creates the GitHub Release and deploys `prod` from that tag; otherwise prod is skipped | dev.showbugai.com, preprod.showbugai.com, and app.showbugai.com when a release was cut |
| Push a tag `vX.Y.Z` by hand | check the tag is on `main`, CI, deploy `prod`, then a GitHub Release with generated notes | app.showbugai.com |
| Run **Deploy** by hand | one environment, from the branch or tag you pick; no CI | the environment you pick |

## How a merge becomes a release

The repo only allows squash merges: the **PR title** becomes the commit on `main` and the **PR description** its body. The commits inside the branch are squashed away and never read. semantic-release reads the commits on `main` since the last tag:

| PR title | Release |
|---|---|
| `feat: ...` | minor (0.1.0 to 0.2.0) |
| `fix: ...` or `perf: ...` | patch (0.1.0 to 0.1.1) |
| `feat!: ...` (a `!` after the type or scope), or a `BREAKING CHANGE:` paragraph in the PR description | major (0.x to 1.0.0, 1.4.2 to 2.0.0) |
| `docs:` `chore:` `ci:` `refactor:` `style:` `test:` `build:` | none: prod stays as it is |

- Titles look like `fix(api): resolve storage paths off the event loop`. The **PR title** check (`.github/workflows/pr-title.yml`) fails a title that is not `type(scope): subject`; make it a required check on `main`. Choosing the right type is up to the author and the reviewer: `chore: add billing page` merges fine and releases nothing.
- A breaking change is `!` in the title, or a paragraph of its own in the description that starts with `BREAKING CHANGE:`. Never start a line with that phrase for any other reason: `BREAKING CHANGE: none` counts as breaking.
- Merges made before the release job starts ship together as the highest bump among them.
- A release is only cut after dev and preprod deployed and passed their smoke checks. The release job's summary says whether it released.
- Release notes list features, bug fixes and performance changes, one line per PR. docs, chore, ci and the rest are left out.
- Prod is deployed by the same run, not by the tag. Tags pushed with the workflow's `GITHUB_TOKEN` do not start other workflows, so the release's tag cannot start the tag flow and deploy twice. (If the release job is ever switched to a personal or App token, it would: a redundant second deploy.)

## First release

semantic-release continues from the highest `v*` tag. With none, the first release is `v1.0.0` and it counts the whole history, so even a `docs:` merge would release. To start at `v0.1.0`, push a baseline tag once, on a commit that is already on `main` (the first release then bumps from it):

```sh
git fetch origin
git tag v0.0.0 <commit-on-main>
git push origin v0.0.0
```

The baseline decides what the first release covers: the commits after it. Tag the last commit before the work that prod already runs to put that work in the first notes; tag the tip of `main` to start clean (the next merge releases only if its own title does). Not needed again.

## Release by hand

A tag you push yourself still works, for example to ship when only `chore:` changes merged. Tag a commit that is on `main` and already green on dev and preprod, once the last merge's run has finished:

```sh
git switch main && git pull --ff-only
git tag -a v0.2.0 -m "v0.2.0: reason"
git push origin v0.2.0
```

Watch the run in Actions. If `prod` has required reviewers, approve the deployment when asked. The release appears under Releases once prod is deployed and healthy.

- Only exact `vMAJOR.MINOR.PATCH` tags deploy (`v1.4.2`, not `v1.4.2-rc1`).
- A tag that is not on `main` fails the first job and nothing is deployed.
- Never move or delete a pushed release tag. To fix a release, merge the fix and let the next one ship.
- semantic-release counts your tag as the last release and numbers the next one from it.

## Deploy by hand

Actions → **Deploy** → **Run workflow**. Choose the branch or tag under *Use workflow from*, the `environment`, and tick `skip_web` for an API-only deploy (the web container keeps its image and restarts with the current secret). The run name shows the ref.

A manual run skips CI and creates no release. Use it to try a branch on `dev`, to redeploy after changing a secret, or to roll back. **Prod only runs from `main` or a `v*` tag**: the `prod` environment refuses any other ref, so a feature branch can go to dev or preprod but not to prod. Prod from `main` deploys whatever `main` is now, released or not; prefer a tag.

From a terminal:

```sh
gh workflow run deploy.yml --ref my-branch -f environment=dev
gh workflow run deploy.yml --ref main -f environment=preprod -f skip_web=true   # API only
```

## Roll back prod

Deploy the previous good tag by hand: Actions → Deploy → Run workflow → *Use workflow from*: **Tag `v0.1.0`** (the release to go back to) → `environment`: `prod`. From a terminal: `gh workflow run deploy.yml --ref v0.1.0 -f environment=prod`. This redeploys that tag's code, scripts and workflow, which passed CI when it was released.

A rollback moves code only. It creates no tag, and the next release is still numbered from the highest tag. Migrations are forward-only (see Rollback in [deploy.md](deploy.md)): if the bad release ran one, fix forward or restore a backup. dev and preprod keep following `main`; merge a `fix:` PR to ship the repair.

## Migrations are expand-then-contract

A deploy migrates the database with the new image first, while the running version still serves, and only then switches over (`infra/aws/server/deploy.sh`). If the new containers never answer `/readyz`, nothing that runs was touched; if something fails after the switch, the script starts the previous image again by itself (kept as `showbug-api:<env>-prev`, and the same for the web). Rolling back by hand does the same. Either way **the previous release runs on the schema the new one migrated**, so a migration must leave the release before it working.

- **Expand** in one release: add a collection, field or index as optional, make the code write it, backfill old rows.
- **Contract** in a later release, once nothing that can still run reads the old shape: make the field required or tighten a `$jsonSchema` validator, then drop the old field, collection or index.
- A validator that starts requiring a field fails the previous release's writes at once, so it never ships in the release that first writes the field. A rename is an expand (add the new field, write both, backfill), a switch of the reads, and a contract (drop the old one), each in its own release.
- Take a backup before a migration that is not purely additive (`bun run backup:mongo -- --db showbug_app`, see [deploy.md](deploy.md)) and say so in the PR.
- The automatic rollback moves code only: a migration is never undone.

## When something fails

- **The release job fails after the tag was pushed** (for example the GitHub Release could not be created): the tag exists, prod was skipped, and a re-run finds nothing new to release. Create the release by hand (`gh release create vX.Y.Z --generate-notes --verify-tag`), then run Deploy by hand for `prod` from that tag.
- **The prod deploy fails or is rejected** after a release: use *Re-run failed jobs*. The release is kept and only prod deploys again. *Re-run all jobs* does not redeploy prod: the commits are already released.
- **A merge did not release**: look at the type in the PR title and at the release job's summary.

## After a deploy

Every deploy ends with a smoke check: `https://<web>/login`, `https://<api>/healthz` and `https://<api>/readyz` (which asks MongoDB) must answer 200; each is retried for up to two minutes. The run summary lists the environment, ref, commit, version (the tag) and URLs.

## Local deploys

Unchanged: `AWS_PROFILE=personal3 scripts/deploy-api-aws.sh dev`. The script uses `AWS_PROFILE` when it is set and otherwise the credentials in the environment, which is what CI provides.

## Publishing the CLI and MCP packages

`@showbug/cli` (the `showbug` command) and `@showbug/mcp` (`showbug-mcp`) are what the docs tell customers and agents to run with `npx`. They are published by their own manual workflow, **Release packages** (`.github/workflows/release-packages.yml`), not by the app's release: a merge to `main` never publishes them. The workflow does nothing, and says so, until the `NPM_TOKEN` secret exists. CI's **packages** job proves on every pull request that the packed tarballs run: `scripts/smoke-packages.sh` builds and packs both, checks what is inside, and runs them with `npx` on Node 20 and 22 against a stub API. Run it yourself the same way (`bash scripts/smoke-packages.sh`); nothing is published.

**Once**

1. npm: own the `@showbug` scope (create the organisation `showbug` on npmjs.com).
2. npm: create a **granular access token** with read and write on packages. The packages do not exist yet, so for the first publish scope it to `@showbug`; give it the shortest expiry you can live with, and tick *bypass two-factor authentication* if the account requires 2FA to publish (CI has no one-time code to type).
3. GitHub: Settings → Environments → **npm-publish**. Add yourself as a required reviewer, limit deployment branches to `main`, and add the token as the environment secret **`NPM_TOKEN`**. An environment secret is only released to a run a reviewer approved.
4. Provenance: both packages publish with `--provenance` (`publishConfig.provenance` is `true` in their `package.json`), which signs where and how they were built. It only works from a **public** GitHub repository, and `repository.url` in both `package.json` files (`git+https://github.com/PriyabrataMo/feedback-agent.git`, with `directory` `packages/cli` and `packages/mcp`) must name that repository: after a rename or a transfer, change it first. A publish from a laptop fails on purpose.
5. Licence: both packages say `SEE LICENSE IN LICENSE`, which grants nothing (all rights reserved). Choose a real licence (MIT, say) and replace the `LICENSE` file and the `license` field in both before the first publish, or nobody has the right to run what they install.

**Each release**

1. Raise `version` in `packages/cli/package.json` or `packages/mcp/package.json` (they are versioned separately, and the bundle prints its own, so there is nothing else to edit). Merge it to `main` with a title that releases no app version, such as `chore(cli): release 0.2.0`: a `feat` or `fix` title would also cut an app release and deploy prod.
2. Actions → **Release packages** → Run workflow. Choose `cli`, `mcp` or `both` and leave **dry run** ticked. It runs the type checks, the tests, the npx smoke test and `npm publish --dry-run`: read the version and the file list (four files each).
3. Run it again with **dry run** unticked and approve the deployment. A real publish only runs from a commit on `main`, and stops early if the version already exists on npm.
4. Check: `npm view @showbug/cli version`, the provenance badge on the package's npm page, and `npx @showbug/cli@latest --version` from an empty directory.
5. Optionally tag the release: `git tag -a cli-v0.2.0 -m "@showbug/cli 0.2.0" && git push origin cli-v0.2.0` (`mcp-v0.2.0` for the other). These tags do not match `vX.Y.Z`, so they start no deploy and semantic-release ignores them.

**When something fails**

- *The version already exists*: npm never lets a version be published twice. Raise it.
- *One package published and the other failed*: run the workflow again with just the other one.
- *A bad release*: publish a fixed patch version and `npm deprecate @showbug/cli@0.2.0 "reason"`. Unpublishing is not a fix.
- *The token expired or was revoked*: create a new one and replace the `NPM_TOKEN` secret.

## Setup (done once)

- AWS: the `showbug-github-deploy` stack (`infra/aws/github-deploy.cfn.yaml`) creates the OIDC provider and the deploy role. The role trusts only jobs bound to the `dev`, `preprod` or `prod` GitHub environment of this repository, so every deploy job sets `environment:`.
- GitHub: environments `dev`, `preprod` and `prod` (`prod`: deployment branches and tags limited to `main` and `v*`); repository variables `AWS_DEPLOY_ROLE_ARN` and `AWS_REGION`; squash merging only, with the PR title and description as the commit message; the **PR title** and CI checks required on `main`. If a tag ruleset limits who may create `v*` tags, let GitHub Actions bypass it: the release job pushes the tag with `GITHUB_TOKEN`.
- Runners are `ubuntu-24.04-arm` for deploys, so the web image is built natively for the machine's arm64 CPU, and `ubuntu-latest` for the release job.
- semantic-release: `.releaserc.json` (branch `main`, tags `v${version}`, the `conventionalcommits` preset, GitHub Releases, no commit back to `main`, no PR or issue comments) and `.github/release/outputs.cjs`, which hands the new version to the prod deploy. The release job holds `contents: write` and nothing else. The package versions are pinned in the `release` job of `deploy.yml`; bump them together. Keep `conventional-changelog-conventionalcommits` on 9.x until `release-notes-generator` supports `conventional-changelog-writer` 9: with 10.x the notes step crashes.
- To try a change to the release setup without releasing, copy the `npx` line from the `release` job, add `--dry-run --no-ci`, and run it from a checkout of `main` with `GITHUB_TOKEN` set (`gh auth token` works). Keep `--dry-run`: with `--no-ci` and no `--dry-run` it publishes.
