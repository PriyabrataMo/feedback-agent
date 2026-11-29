# Local development = the dev environment

`scripts/dev-local.sh` runs the API and the web app natively (no Docker) with the dev configuration: the
dev secrets, the dev database (`showbug_dev` on Atlas) and the dev S3 prefix (`showbug/dev`). Anything you
create locally is real dev data, so prefix test names with `qa-`.

```bash
scripts/dev-local.sh pull     # write apps/api/.env.dev-local and apps/web/.env.dev-local (gitignored, mode 600)
scripts/dev-local.sh status   # read-only: migrations of this working tree that dev has not applied
scripts/dev-local.sh up       # api + web; Ctrl-C stops them. It does not start the delivery worker
scripts/dev-local.sh worker   # only on purpose: it competes with dev's own worker (see "Shared queue")
```

You need the AWS CLI with the `personal3` profile (override with `SHOWBUG_AWS_PROFILE`), `uv` and `bun`.
Ports default to 8000 (API) and 3000 (web); set `API_PORT` / `WEB_PORT` before `pull` to change them,
because the public URLs are written into the env files.

What differs from the dev box: only the public URLs and origins (localhost), and the web app gets no
`MONGODB_URI`, so the waitlist form fails locally instead of writing to the shared waitlist databases.

Things to know:

- **Migrations.** `APP_ENV=dev`, as on the box: the API never migrates by itself and refuses to start
  while your tree has migrations dev lacks. That is the guard, not a bug. A migration reaches dev through
  a deploy; do not run `python -m app.cli migrate` from a branch.
- **Sign-in.** Use the demo sign-in (the email is `DEMO_LOGIN_EMAIL`; the password is in the
  `showbug/demo-login` secret). Google sign-in does not work on localhost: the redirect is not registered.
- **Widget origins.** A project only accepts the widget from its allowed origins, so add
  `http://localhost:<port>` of the page you embed it in.
- **Shared queue.** `up` starts no delivery worker. Dev's deployed worker and a local one claim from the
  same delivery queue, in dev's database, so a local worker takes dev's webhook and ticket deliveries and
  sends them with your unmerged code (a ticket can then link to `localhost`). `scripts/dev-local.sh worker`
  starts one anyway and prints a warning; use it only to test worker code, and stop it when you are done.
  Without one, what you record locally is delivered by dev's worker, with dev's code and links.
- **AWS profile.** The script clears `AWS_DEFAULT_PROFILE`: boto3 reads it before `AWS_PROFILE`, and a
  shell that carries an SSO profile there breaks every S3 call with an expired-token error.
- **Secrets.** The script never prints a value and refuses to write an env file that is not gitignored.

## API tests

The suite runs against a real MongoDB replica set, in parallel (`-n auto --dist worksteal`, set in
`apps/api/pyproject.toml`). Each xdist worker migrates a database of its own once and empties it between
tests. About 25 s on a 15-core laptop, 3 min in one process.

```bash
docker run -d --name showbug-test-mongo -p 127.0.0.1:27571:27017 mongo:8.0 --replSet rs0 --bind_ip_all \
  --wiredTigerCacheSizeGB 0.25
docker exec showbug-test-mongo mongosh --quiet --eval 'rs.initiate({_id:"rs0",members:[{_id:0,host:"127.0.0.1:27017"}]})'
cd apps/api
TEST_MONGODB_URI='mongodb://127.0.0.1:27571/?replicaSet=rs0&directConnection=true' uv run pytest -q
uv run pytest -n0 tests/test_api.py::test_auth_gates   # one process: for --pdb, or a single test
```

Without `TEST_MONGODB_URI`, set `MONGOD_BIN` and the run starts one throwaway mongod for all its workers.
A small WiredTiger cache matters when Docker's VM is shared: every test database's collections and indexes
hold server memory, and an out-of-memory kill shows up as tests stuck on server selection.
