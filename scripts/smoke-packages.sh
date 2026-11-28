#!/usr/bin/env bash
# The CLI and MCP packages as a user gets them. Builds @showbug/cli and @showbug/mcp, packs each with npm, checks
# what is in the tarball, then runs the tarballs through `npx` in an empty directory against a stub API on localhost.
# Nothing is published. Everything runs in a temp directory: the npm cache, npm's user config and the CLI's config
# dir are the temp one's, the environment is cleared (a SHOWBUG_TOKEN of yours cannot leak in) and npm is offline,
# so a dependency that slipped into a package fails here instead of on a customer's machine.
# Needs bun (the build) and the node, npm and npx a user has. CI runs it on Node 20 and 22 (.github/workflows/ci.yml).
#   bash scripts/smoke-packages.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
STUB_PID=""
MAX_TARBALL_BYTES=262144 # a CLI is a few tens of KB; this catches a node_modules or a fixture packed by mistake

cleanup() {
  if [ -n "$STUB_PID" ]; then kill "$STUB_PID" 2>/dev/null || true; fi
  rm -rf "$WORK"
}
trap cleanup EXIT

say() { printf '%s\n' "$*"; }
ok() { printf '  ok  %s\n' "$*"; }
die() { printf 'smoke: FAIL: %s\n' "$*" >&2; exit 1; }

for tool in bun node npm npx tar; do command -v "$tool" >/dev/null || die "$tool is not installed"; done
say "node $(node --version), npm $(npm --version), bun $(bun --version)"

# --- build and pack -----------------------------------------------------------------------------------

# `npm pack` runs each package's `prepack` (build, then scripts/check-bin.mjs): the path a release takes.
pack() { # <cli|mcp>: leaves the tarball in $WORK/tarballs/<name>/
  (cd "$ROOT/packages/$1" && bun run build >/dev/null) || die "the build of @showbug/$1 failed"
  mkdir -p "$WORK/tarballs/$1"
  (cd "$ROOT/packages/$1" && npm pack --pack-destination "$WORK/tarballs/$1" >/dev/null) \
    || die "npm pack of @showbug/$1 failed"
}

say "== build and pack"
pack cli
pack mcp
CLI_TGZ="$(ls "$WORK"/tarballs/cli/*.tgz)"
MCP_TGZ="$(ls "$WORK"/tarballs/mcp/*.tgz)"

check_tarball() { # <name> <tarball> <bin file in the package>
  local name="$1" tgz="$2" bin="$3" listed extra dir
  listed="$(tar -tzf "$tgz")"
  # Only the manifest, the licence, the readme and what the build wrote: no sources, tests, configs or env files.
  extra="$(printf '%s\n' "$listed" | grep -Ev '^package/(package\.json|README\.md|LICENSE|dist/[^/]+)$' || true)"
  [ -z "$extra" ] || die "$name's tarball holds files it should not: $(printf '%s' "$extra" | tr '\n' ' ')"
  for need in package.json README.md LICENSE "$bin"; do
    printf '%s\n' "$listed" | grep -qx "package/$need" || die "$name's tarball has no $need"
  done
  [ "$(wc -c <"$tgz")" -le "$MAX_TARBALL_BYTES" ] || die "$name's tarball is over $MAX_TARBALL_BYTES bytes"

  dir="$WORK/unpacked/$name"
  mkdir -p "$dir"
  tar -xzpf "$tgz" -C "$dir"
  [ "$(head -n 1 "$dir/package/$bin")" = '#!/usr/bin/env node' ] || die "$name: $bin has no node shebang"
  [ -x "$dir/package/$bin" ] || die "$name: $bin is not executable inside the tarball"
  if grep -rEq 'sbp_[A-Za-z0-9_-]{43}|-----BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36}' "$dir"; then
    die "$name's tarball contains something that looks like a credential"
  fi
  ok "$name: only package.json, README.md, LICENSE and dist/; $bin has its shebang and exec bit; $(wc -c <"$tgz" | tr -d ' ') bytes"
}

say "== the tarballs"
check_tarball @showbug/cli "$CLI_TGZ" dist/cli.js
check_tarball @showbug/mcp "$MCP_TGZ" dist/mcp.js

# --- a stub API ---------------------------------------------------------------------------------------

STUB_TOKEN="sbp_$(printf 's%.0s' $(seq 1 43))"
BAD_TOKEN="sbp_$(printf 'x%.0s' $(seq 1 43))"
STUB_JS="$(
  cat <<'JS'
const http = require("node:http");
const fs = require("node:fs");
const token = process.env.STUB_TOKEN;
const ME = {
  user: { id: "usr_smoke", email: "smoke@example.com", name: "Smoke Test" },
  orgs: [{ id: "org_smoke", name: "Smoke Org", slug: "smoke", status: "active", role: "admin" }],
  token: { id: "tok_smoke", name: "smoke", scopes: ["org:read"], expiresAt: "2099-01-01T00:00:00Z" },
};
const send = (res, status, body) => {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
};
http
  .createServer((req, res) => {
    let raw = "";
    req.on("data", (chunk) => (raw += chunk));
    req.on("end", () => {
      if (req.headers.authorization !== `Bearer ${token}`)
        return send(res, 401, { error: { code: "unauthenticated", message: "The token is not valid." } });
      if (req.method === "GET" && req.url.split("?")[0] === "/api/v1/me") return send(res, 200, ME);
      if (req.method === "POST" && req.url === "/mcp") {
        const message = JSON.parse(raw);
        if (message.id === undefined) return res.writeHead(202).end(); // a notification
        const result =
          message.method === "initialize"
            ? {
                protocolVersion: message.params?.protocolVersion ?? "2025-06-18",
                capabilities: { tools: {} },
                serverInfo: { name: "showbug-stub", version: "0" },
              }
            : message.method === "tools/list"
              ? { tools: [{ name: "get_me", description: "Who the token is.", inputSchema: { type: "object", properties: {} } }] }
              : {};
        return send(res, 200, { jsonrpc: "2.0", id: message.id, result });
      }
      send(res, 404, { error: { code: "not_found", message: "No such endpoint." } });
    });
  })
  .listen(0, "127.0.0.1", function () {
    fs.writeFileSync(process.env.STUB_PORT_FILE, String(this.address().port));
  });
JS
)"
STUB_PORT_FILE="$WORK/stub.port" STUB_TOKEN="$STUB_TOKEN" node -e "$STUB_JS" &
STUB_PID=$!
disown "$STUB_PID" # so bash does not report its death at cleanup
for _ in $(seq 1 100); do
  [ -s "$WORK/stub.port" ] && break
  sleep 0.1
done
if ! { [ -s "$WORK/stub.port" ] && kill -0 "$STUB_PID" 2>/dev/null; }; then die "the stub API did not start"; fi
API="http://127.0.0.1:$(cat "$WORK/stub.port")"

# --- run the tarballs the way a user's npx does -------------------------------------------------------

mkdir -p "$WORK/clean" "$WORK/xdg" "$WORK/npm-cache"
: >"$WORK/npmrc-user" # no registry and no auth: nothing from this machine's own .npmrc
: >"$WORK/npmrc-global"
# An empty directory (no workspace to resolve a bin from), a clean environment and an empty npm cache. Of the
# caller's variables only SB_TOKEN and SB_API pass, as SHOWBUG_TOKEN and SHOWBUG_API_URL (`SB_TOKEN=... cli whoami`).
user() {
  (cd "$WORK/clean" && env -i PATH="$PATH" HOME="$HOME" XDG_CONFIG_HOME="$WORK/xdg" \
    NPM_CONFIG_CACHE="$WORK/npm-cache" NPM_CONFIG_USERCONFIG="$WORK/npmrc-user" NPM_CONFIG_GLOBALCONFIG="$WORK/npmrc-global" \
    NPM_CONFIG_OFFLINE=true NPM_CONFIG_AUDIT=false NPM_CONFIG_FUND=false NPM_CONFIG_UPDATE_NOTIFIER=false \
    NO_COLOR=1 ${SB_TOKEN:+"SHOWBUG_TOKEN=$SB_TOKEN"} ${SB_API:+"SHOWBUG_API_URL=$SB_API"} "$@")
}
cli() { user npx --yes --package "$CLI_TGZ" showbug "$@"; }
mcp() { user npx --yes --package "$MCP_TGZ" showbug-mcp; }

# Evaluates a JS expression over `d`, the JSON values in a file (one per line), and fails the run when it is false.
expect_json() { # <description> <file> <expression>
  # shellcheck disable=SC2016 # the JavaScript is meant to reach node as written
  JSON_FILE="$2" JSON_EXPR="$3" node -e '
    const d = require("node:fs").readFileSync(process.env.JSON_FILE, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
    process.exit(new Function("d", `return (${process.env.JSON_EXPR})`)(d) ? 0 : 1);
  ' || die "$1"
  ok "$1"
}
status_of() { # runs the rest, keeps stdout in $WORK/out and stderr in $WORK/err, prints the exit status
  local code=0
  "$@" >"$WORK/out" 2>"$WORK/err" || code=$?
  printf '%s' "$code"
}

say "== @showbug/cli, from its tarball"
RAN="$(user npx --yes --package "$CLI_TGZ" -c 'command -v showbug')"
case "$RAN" in
  "$ROOT"/*) die "showbug ran from the workspace ($RAN), not from the tarball" ;;
  */_npx/*) ok "showbug is the tarball's bin, installed by npx in a temp cache" ;;
  *) die "showbug resolved to $RAN, which is not an npx install of the tarball" ;;
esac
WANT="$(node -p "require('$ROOT/packages/cli/package.json').version")"
GOT="$(cli --version)"
[ "$GOT" = "$WANT" ] || die "showbug --version printed '$GOT', not '$WANT'"
ok "showbug --version is $WANT"
cli --help | grep -q 'Usage: showbug' || die "showbug --help does not print its usage"
ok "showbug --help prints its usage"

[ "$(SB_TOKEN="$STUB_TOKEN" SB_API="$API" status_of cli whoami --json)" = 0 ] || die "whoami failed: $(cat "$WORK/err")"
expect_json "whoami reaches the stub API and prints who the token is" "$WORK/out" \
  'd.length === 1 && d[0].user.email === "smoke@example.com" && d[0].orgs[0].id === "org_smoke"'

[ "$(SB_TOKEN="$BAD_TOKEN" SB_API="$API" status_of cli whoami)" = 3 ] || die "a token the API refuses should exit 3"
grep -q 'unauthenticated' "$WORK/err" || die "the refused token's error does not name its code"
ok "a refused token exits 3 and says unauthenticated"

[ "$(status_of cli whoami)" = 3 ] || die "no token should exit 3"
ok "no token exits 3"

say "== @showbug/mcp, from its tarball"
INIT='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke","version":"0"}}}'
NOTE='{"jsonrpc":"2.0","method":"notifications/initialized"}'
LIST='{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
printf '%s\n' "$INIT" "$NOTE" "$LIST" | SB_TOKEN="$STUB_TOKEN" SB_API="$API" mcp >"$WORK/out" 2>"$WORK/err" \
  || die "showbug-mcp exited with an error: $(cat "$WORK/err")"
expect_json "initialize and tools/list are answered, the notification is not" "$WORK/out" \
  'd.length === 2 && d.find((m) => m.id === 1).result.serverInfo.name === "showbug-stub" && d.find((m) => m.id === 2).result.tools.some((t) => t.name === "get_me")'
! grep -q 'showbug-mcp:' "$WORK/err" || die "the bridge wrote diagnostics to stderr: $(cat "$WORK/err")"
ok "nothing on stderr"

printf '%s\n' "$INIT" | SB_TOKEN="$BAD_TOKEN" SB_API="$API" mcp >"$WORK/out" 2>"$WORK/err" \
  || die "showbug-mcp should exit cleanly when the API refuses the token: $(cat "$WORK/err")"
expect_json "a refused token becomes a JSON-RPC error and the bridge exits cleanly" "$WORK/out" \
  'd.length === 1 && d[0].id === 1 && d[0].error.code === -32000'

[ "$(status_of mcp </dev/null)" = 1 ] || die "showbug-mcp without a token should exit 1"
grep -q 'SHOWBUG_TOKEN' "$WORK/err" || die "showbug-mcp without a token does not say what to set"
ok "no token exits 1 and says to set SHOWBUG_TOKEN"

say "smoke ok: both tarballs build, pack, install and run under npx on node $(node --version)"
