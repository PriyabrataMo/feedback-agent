# @showbug/cli

`showbug` runs a whole Showbug account from a terminal or an AI agent: projects, SDK keys,
allowed origins, connections, integrations, deliveries, sessions, members and invites. No dependencies;
Node 20+ or Bun.

```sh
bunx @showbug/cli --help      # or: npm i -g @showbug/cli
```

## Sign in

Create an API token (`sbp_...`) in the dashboard under Settings, API tokens. Then:

```sh
showbug login     # asks for the token (not echoed), checks it, saves it
showbug whoami    # user, organisation, scopes, expiry
```

| Setting | Flag        | Environment       | Default                                        |
| ------- | ----------- | ----------------- | ---------------------------------------------- |
| Token   | `--token`   | `SHOWBUG_TOKEN`   | the saved login                                |
| API URL | `--api-url` | `SHOWBUG_API_URL` | saved login, else `https://api.showbugai.com`  |
| Org     | `--org`     | `SHOWBUG_ORG`     | the token's only organisation, cached by login |

Flags beat the environment, which beats the config file (`~/.config/showbug/config.json`, or
under `$XDG_CONFIG_HOME`; mode 0600). In CI set `SHOWBUG_TOKEN` and skip `login`; add
`SHOWBUG_ORG` to skip the org lookup. Dev API: `https://dev-api.showbugai.com`.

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
