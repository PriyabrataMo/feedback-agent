# Numbered builds deployed by hand replace semantic-release

Every merge to `main` that passes CI makes one **Build** (API and web images together), numbered by the build workflow's GitHub run number and stored in S3 under `builds/<n>/`. Dev deploys it automatically; preprod and prod get a build only when someone chooses its number, and prod accepts only a build that passed preprod. This replaces semantic-release and the `vX.Y.Z` tags that deployed prod on every `feat` or `fix` merge: with two developers, choosing *when* prod changes mattered more than a version derived from PR titles, and deploying the exact bytes that passed preprod mattered more than rebuilding from a tag. The old `v*` tags stay as history.

## Considered Options

- **ECR for the images.** The better tool (immutable tags, layer reuse, `docker pull`, count-based expiry), rejected to keep one store the team already runs: the images are `docker save` tarballs in the existing bucket, loaded on the box with `docker load`.
- **Building only the part that changed.** Rejected: "build N" would no longer name one complete app, and every deploy and rollback would have to work out which build supplies which part. A deploy can still replace only the API or only the web from a build.

## Consequences

- A build holds app images only. `deploy.sh` and the Caddyfile come from `main` at deploy time, so rolling back a build never rolls back the deploy machinery or the Caddy configuration shared by all environments.
- Builds live under the bucket's lifecycle rule and expire with everything else in it.
- `build.yml` is a top-level workflow, never called with `workflow_call`: a called workflow sees its caller's `run_number`, so builds made through another workflow would get numbers from a second counter and collide. The Deploy workflow follows it with `workflow_run` instead.
