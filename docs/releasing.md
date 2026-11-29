# Builds and deploys

Every merge to `main` that passes CI makes a numbered **build** (API and web images, stored under `builds/<N>/` in the bucket) and deploys it to dev. Preprod and prod are deployed by hand, by build number.

## Deploy by hand

Actions → **Deploy** → **Run workflow**, or:

```sh
scripts/builds.sh list                                             # recent builds and the environments they passed
gh workflow run deploy.yml -f environment=preprod -f build=42
gh workflow run deploy.yml -f environment=prod -f build=42 -f components=api
```

- An empty `build` means the newest `main` build (prod: the newest that passed preprod).
- Prod accepts a build only after it passed preprod. Preprod and prod refuse branch builds. `force` overrides both.
- Every deploy smoke-checks that the environment reports the build number it was given.

## Roll back

Deploy the older build number. The workflow warns that it is a rollback but does not refuse it.

**After migration `0007_connections`, roll forward once the new build has served traffic.** Going back to a build from before it is safe only in its first minutes. The old build reads each Linear and GitHub destination's own credentials, but the new build keeps a refreshed Linear OAuth token on the connection only, and Linear spends the old refresh token when it hands out a new one: after the first refresh the old build's copy is dead, and every migrated Linear OAuth destination would have to be connected again by hand. A destination the new build created has no credentials of its own, so the old build sends it nothing. The other way round, a destination the old build creates after the backfill has no connection until `python -m app.cli adopt-connections` runs ([integrations.md](integrations.md)).

## Migrations are expand-then-contract

A deploy migrates the database with the new image first, while the running version still serves, and only then switches over (`infra/aws/server/deploy.sh`). If the new containers never answer `/readyz`, nothing that runs was touched; if something fails after the switch, the script starts the previous image again by itself (kept as `showbug-api:<env>-prev`, and the same for the web). Rolling back by hand does the same. Either way **the previous build runs on the schema the new one migrated**, so a migration must leave the build before it working.

- **Expand** in one build: add a collection, field or index as optional, make the code write it, backfill old rows.
- **Contract** in a later build, once nothing that can still run reads the old shape: make the field required or tighten a `$jsonSchema` validator, then drop the old field, collection or index.
- A validator that starts requiring a field fails the previous build's writes at once, so it never ships in the build that first writes the field. A rename is an expand (add the new field, write both, backfill), a switch of the reads, and a contract (drop the old one), each in its own build.
- Take a backup before a migration that is not purely additive (`bun run backup:mongo -- --db showbug_app`, see [deploy.md](deploy.md)) and say so in the PR.
- The automatic rollback moves code only: a migration is never undone.
