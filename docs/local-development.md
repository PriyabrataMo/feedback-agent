# Local development = the dev environment

`scripts/dev-local.sh` runs the API, the delivery worker and the web app natively (no Docker) with the
dev configuration: the dev secrets, the dev database (`showbug_dev` on Atlas) and the dev S3 prefix
(`showbug/dev`). Anything you create locally is real dev data, so prefix test names with `qa-`.

```bash
scripts/dev-local.sh pull     # write apps/api/.env.dev-local and apps/web/.env.dev-local (gitignored, mode 600)
scripts/dev-local.sh status   # read-only: migrations of this working tree that dev has not applied
scripts/dev-local.sh up       # api + worker + web; Ctrl-C stops them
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
- **Shared queue.** Your local worker and the deployed dev worker claim from the same delivery queue,
  so either may send a given webhook or ticket.
- **AWS profile.** The script clears `AWS_DEFAULT_PROFILE`: boto3 reads it before `AWS_PROFILE`, and a
  shell that carries an SSO profile there breaks every S3 call with an expired-token error.
- **Secrets.** The script never prints a value and refuses to write an env file that is not gitignored.
