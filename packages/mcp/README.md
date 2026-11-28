# @showbug/mcp

A stdio bridge to the Showbug MCP endpoint (`POST {apiUrl}/mcp`), for MCP clients that speak
stdio only. The tools are defined by the API from its own operations, so this package only
moves JSON-RPC messages and never goes stale. No dependencies; Node 20+ or Bun.

Create an API token (`sbp_...`) in the dashboard under Settings, API tokens. The tools a
client sees are the ones that token's scopes allow; destructive tools say so in their
description.

## Claude Code

```sh
claude mcp add showbug --env SHOWBUG_TOKEN=sbp_... -- bunx @showbug/mcp
```

## Cursor

`~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "showbug": {
      "command": "bunx",
      "args": ["@showbug/mcp"],
      "env": { "SHOWBUG_TOKEN": "sbp_..." }
    }
  }
}
```

## Without the bridge

A client that speaks streamable HTTP and can set a header does not need this package:

```sh
claude mcp add --transport http showbug https://api.showbugai.com/mcp \
  --header "Authorization: Bearer sbp_..."
```

## Environment

| Variable          | Required | Meaning                                                                     |
| ----------------- | -------- | --------------------------------------------------------------------------- |
| `SHOWBUG_TOKEN`   | yes      | The API token. Missing or malformed: one line on stderr, exit 1.            |
| `SHOWBUG_API_URL` | no       | Default `https://api.showbugai.com` (dev: `https://dev-api.showbugai.com`). |

## Behaviour

- One JSON-RPC message (or batch) per stdin line, posted as is with the bearer token and the
  `MCP-Protocol-Version` from the client's `initialize`. Messages run concurrently.
- Answers come back one per stdout line. Notifications (HTTP 202) print nothing. stdout carries
  only JSON-RPC; diagnostics go to stderr.
- A transport or HTTP failure on a request becomes a JSON-RPC error (`-32000`) for that request
  and the bridge keeps running. HTTP 401 means the token is invalid, expired or revoked.
- It exits when stdin closes, after in-flight requests finish. The token is never printed.
