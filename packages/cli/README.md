# @showbug/cli

`showbug` runs a whole Showbug account from a terminal or an AI agent: projects, SDK keys,
allowed origins, connections, integrations, deliveries, sessions, members and invites. No dependencies;
Node 20+ or Bun.

```sh
bunx @showbug/cli --help      # or: npm i -g @showbug/cli
```

## Sign in

```sh
showbug login                       # opens the dashboard: approve the code shown, and the token is saved
showbug login --scopes developer    # read-only by default; developer, full, or scope names
showbug login --no-browser          # print the link instead (SSH, containers, agents)
showbug whoami                      # user, organisation, scopes, expiry
```

`login` asks the API for a one-time code, shows it with a link, and waits while you approve it in
the dashboard (`/device`). The code lasts ten minutes and works once; the token it makes is a normal
API token you can revoke under Settings, API tokens. With `--json` the code is one JSON line on
stderr, so an agent can show the link to a person.

Already have a token (`sbp_...`)? `showbug login --token sbp_...`, `--stdin` (or pipe it in), or
`--paste` to type it without echo.

| Setting | Flag        | Environment       | Default                                        |
| ------- | ----------- | ----------------- | ---------------------------------------------- |
| Token   | `--token`   | `SHOWBUG_TOKEN`   | the saved login                                |
| API URL | `--api-url` | `SHOWBUG_API_URL` | saved login, else `https://api.showbugai.com`  |
| Org     | `--org`     | `SHOWBUG_ORG`     | the token's only organisation, cached by login |

Flags beat the environment, which beats the config file (`~/.config/showbug/config.json`, or
under `$XDG_CONFIG_HOME`; mode 0600). In CI set `SHOWBUG_TOKEN` and skip `login`; add
`SHOWBUG_ORG` to skip the org lookup. Dev API: `https://dev-api.showbugai.com`.

## Install the widget, and check it

```sh
showbug init                        # detect Next.js / React / HTML, pick or create a project,
                                    # allow localhost, add the script, print the diff, ask once
showbug init --yes --origin https://shop.example.com   # no questions (CI, agents)
showbug init --dry-run              # only show what would change
showbug snippet prj_123             # the script tag, to add by hand
showbug doctor                      # config, API, token, organisation
showbug doctor --project prj_123 --url http://localhost:3000   # plus keys, origins and the page
```

`init` signs in first (developer scopes) when there is no token. In a Next.js app it adds the
`Script` component to `app/layout.tsx` (or `pages/_app.tsx`) and the public key to `.env.local`;
in a plain page or single-page app it adds the `<script>` tag to `index.html`. Running it again
changes nothing. `doctor` prints a `fix:` command under every failed check and exits 1 when one
failed (`--json`: `{ok, checks:[{check, ok, detail, fix}]}`).

## Examples

`showbug --help` lists every command, `showbug <command> --help` its arguments and flags.

```sh
showbug projects create "Storefront" --origin https://shop.example.com
showbug keys create prj_123 --label web
showbug origins add prj_123 https://staging.example.com
showbug integrations add-webhook prj_123 --url https://example.com/hook --events ticket.created
showbug connections connect-linear --api-key lin_api_...   # once per organisation; prints con_...
showbug integrations add-linear prj_123 --connection con_789 --team-id <team id>
showbug integrations update prj_123 dst_456 --paused true
showbug sessions list --status ended --all --json
showbug keys revoke prj_123 key_456 --yes
showbug usage --period 2026-11                # the plan and a month's usage (owners and admins)
showbug api GET /orgs/{org}/audit --json      # anything the commands do not cover
```

## Output and safety

- Human output is plain tables and `key: value` lines. `--json` prints the API's JSON body
  (`{"ok":true}` for 204) and writes errors to stderr as `{"error":{"code","message","status"}}`.
- `sessions list`, `deliveries list` and `audit` take `--limit` and `--cursor`; `--all` follows
  `nextCursor` and merges the pages into one result.
- Destructive commands (revoke, remove, `api DELETE`) need `--yes`, or a `y` at the prompt.
  With no terminal and no `--yes` they exit 2 without calling the API.
- Creates send a fresh `Idempotency-Key` (or `--idempotency-key`). Network errors and 429, 502,
  503, 504 are retried up to 3 times, honouring `Retry-After`: always for GET and DELETE, for
  POST and PATCH only with a key. The token is never printed.

## Exit codes

`0` ok, `1` the API refused the request (404, 422, 429, 5xx), `2` usage error, `3` auth error
(401, 403, or no token configured), `4` network error.
