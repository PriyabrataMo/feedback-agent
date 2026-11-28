#!/usr/bin/env bash
# First-time setup for local development. Safe to run again.
#
#   scripts/setup.sh              set everything up (the steps below)
#   scripts/setup.sh --check      change nothing: report what is installed and what is still missing
#   scripts/setup.sh --dry-run    change nothing: print what a real run would do
#   scripts/setup.sh --skip-sdk   everything except `bun run build:sdk`
#
# A real run, in order:
#   1. Tools. bun, uv (and a Python >= 3.12 for it), node (Next.js needs >= 20.9), openssl, and mongod
#      or Docker. A missing required tool is reported, and then nothing is changed.
#   2. Dependencies. `bun install` at the repo root and `uv sync --locked` in apps/api. With --locked
#      uv stops with an error instead of rewriting uv.lock when it is out of date.
#   3. Env files. apps/api/.env and apps/web/.env.local are created from their .env.example ONLY when
#      they do not exist (mode 600). In a new file SECRETS_KEY (API) and WAITLIST_IP_SALT (web) get a
#      random value. A file that already exists is never modified: the script reports which keys the
#      template documents that the file does not mention, and which are still empty. It prints key
#      names, never values.
#   4. MongoDB. `scripts/dev-mongo.sh start`: a one-node replica set on 127.0.0.1:27017. Like
#      scripts/dev.sh it does nothing when MONGODB_URI (environment, else apps/api/.env) names some
#      other database (Atlas, a mongod on another port). When the URI names 127.0.0.1:27017 and
#      something that is not this script's mongod answers there (a compose mongo), that is used as is.
#   5. SDK bundle. `bun run build:sdk` into apps/web/public/sdk (not with --skip-sdk).
#   6. Migrations. `cd apps/api && uv run --no-sync python -m app.cli migrate`. Only against a database
#      on this machine, and only while APP_ENV is development or test. Skipped with a note when the
#      operator CLI is not in this checkout.
# A step that fails is reported, the steps that depend on it are skipped, and the exit status is 1.
#
# Exit codes: 0 done (with --check: nothing is left to do), 1 a step failed or something is missing,
# 2 bad usage.
#
# Environment (all optional):
#   MONGO_PORT (27017), MONGO_DATA_DIR (<repo>/.data/mongo), and MONGOD_BIN, MONGOSH_BIN, WAIT_SECS,
#   WT_CACHE_GB, which go to scripts/dev-mongo.sh
#   API_ENV_FILE, WEB_ENV_FILE            the env files (default apps/api/.env, apps/web/.env.local)
#   API_ENV_EXAMPLE, WEB_ENV_EXAMPLE      their templates (default: the .env.example next to them)
# The last four exist so tests can run against copies. NO_COLOR turns colors off.
#
# Written for bash 3.2 (macOS): no associative arrays, no mapfile, no ${var,,}.

# shellcheck disable=SC2329
# (shellcheck 0.11 reports the functions the EXIT trap runs, cleanup, as "never invoked" once the
# script ends in `exit`. They are invoked: see `trap cleanup EXIT` below.)
set -u
set -o pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_DIR="$ROOT/apps/api"
WEB_DIR="$ROOT/apps/web"
API_ENV_FILE="${API_ENV_FILE:-$API_DIR/.env}"
WEB_ENV_FILE="${WEB_ENV_FILE:-$WEB_DIR/.env.local}"
API_ENV_EXAMPLE="${API_ENV_EXAMPLE:-$API_DIR/.env.example}"
WEB_ENV_EXAMPLE="${WEB_ENV_EXAMPLE:-$WEB_DIR/.env.example}"
MONGO_PORT="${MONGO_PORT:-27017}"
MONGO_DATA_DIR="${MONGO_DATA_DIR:-$ROOT/.data/mongo}"
DEV_MONGO="$ROOT/scripts/dev-mongo.sh"
SDK_DIR="$WEB_DIR/public/sdk"
LOCAL_URI="mongodb://127.0.0.1:$MONGO_PORT/?replicaSet=rs0"

# Minimums, and why:
MIN_BUN=1.2.0    # bun.lock (the text lockfile) is the default from 1.2
MIN_UV=0.5.0     # [dependency-groups] in apps/api/pyproject.toml needs uv >= 0.4.27
MIN_NODE=20.9.0  # apps/web/node_modules/next/package.json: "engines": {"node": ">=20.9.0"}
MIN_PYTHON=3.12  # apps/api/pyproject.toml: requires-python

MODE=run # run | check | dry
SKIP_SDK=0

usage() {
  cat <<'EOF'
usage: scripts/setup.sh [--check | --dry-run] [--skip-sdk]

  (no option)   install dependencies, create the env files, start MongoDB, build the SDK, migrate
  --check       change nothing; report what is installed and what is still missing
  --dry-run     change nothing; print what a real run would do
  --skip-sdk    do not run `bun run build:sdk`
  -h, --help    this text

Safe to run again. Existing env files are never modified. See the header of this file for the steps.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --check | --dry-run)
      want=check
      if [ "$1" = "--dry-run" ]; then want=dry; fi
      if [ "$MODE" != run ] && [ "$MODE" != "$want" ]; then
        printf 'setup: --check and --dry-run cannot be combined\n' >&2
        exit 2
      fi
      MODE="$want"
      ;;
    --skip-sdk) SKIP_SDK=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      printf 'setup: unknown option: %s\n' "$1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

case "$MONGO_PORT" in '' | *[!0-9]*)
  printf 'setup: MONGO_PORT must be a number, got %s\n' "$MONGO_PORT" >&2
  exit 2
  ;;
esac

# ---------------------------------------------------------------------------------------------
# Output

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_OK=$'\033[32m' C_WARN=$'\033[33m' C_BAD=$'\033[31m' C_DIM=$'\033[2m' C_BOLD=$'\033[1m' C_OFF=$'\033[0m'
else
  C_OK='' C_WARN='' C_BAD='' C_DIM='' C_BOLD='' C_OFF=''
fi

FAILS=0
TODOS=0
NEEDS=() # "file: KEY (what it is for)": credentials the user still has to supply

section() { printf '\n%s%s%s\n' "$C_BOLD" "$*" "$C_OFF"; }
ok() { printf '  %sok%s    %s\n' "$C_OK" "$C_OFF" "$*"; }
info() { printf '        %s\n' "$*"; }
warn() { printf '  %swarn%s  %s\n' "$C_WARN" "$C_OFF" "$*"; }
skip() { printf '  %sskip%s  %s\n' "$C_DIM" "$C_OFF" "$*"; }
would() { printf '  %swould%s %s\n' "$C_DIM" "$C_OFF" "$*"; }
todo() {
  printf '  %stodo%s  %s\n' "$C_WARN" "$C_OFF" "$*"
  TODOS=$((TODOS + 1))
}
fail() {
  printf '  %sFAIL%s  %s\n' "$C_BAD" "$C_OFF" "$*"
  FAILS=$((FAILS + 1))
}

# ---------------------------------------------------------------------------------------------
# Small helpers

TMP_FILES=()
RT_PID="" # the command run_timeout is waiting for, so an interrupt does not leave it behind
cleanup() {
  local f
  if [ -n "$RT_PID" ]; then kill "$RT_PID" 2>/dev/null; fi
  for f in ${TMP_FILES[@]+"${TMP_FILES[@]}"}; do rm -f "$f"; done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

have() { command -v "$1" >/dev/null 2>&1; }

rel() { printf '%s' "${1#"$ROOT"/}"; }

# The first dotted number in a string: "uv 0.12.10 (abc 2026-01-01)" -> 0.12.10, "v26.1.0" -> 26.1.0.
first_version() {
  printf '%s\n' "$1" | sed -n 's/[^0-9]*\([0-9][0-9]*\(\.[0-9][0-9]*\)*\).*/\1/p' | sed -n '1p'
}

# version_ge A B: is A >= B? Dotted numbers, up to three parts, a missing part counts as 0.
version_ge() {
  local a b i x y
  IFS=. read -r -a a <<<"$1"
  IFS=. read -r -a b <<<"$2"
  for i in 0 1 2; do
    x="${a[$i]:-0}"
    y="${b[$i]:-0}"
    if [ "$x" -gt "$y" ]; then return 0; fi
    if [ "$x" -lt "$y" ]; then return 1; fi
  done
  return 0
}

# Run "$@" with its output going to the file $2, and at most $1 seconds to finish (no GNU timeout on
# macOS). Status 124 when it had to be killed.
run_timeout() {
  local secs="$1" out="$2" pid ticks=0 limit rc
  shift 2
  "$@" >"$out" 2>&1 &
  pid=$!
  RT_PID="$pid"
  limit=$((secs * 10))
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$ticks" -ge "$limit" ]; then
      kill "$pid" 2>/dev/null
      { wait "$pid"; } 2>/dev/null
      RT_PID=""
      return 124
    fi
    sleep 0.1
    ticks=$((ticks + 1))
  done
  wait "$pid"
  rc=$?
  RT_PID=""
  return "$rc"
}

# Connection strings can carry a password: whatever is printed from a command's output goes through here.
redact() { sed -E 's#(mongodb(\+srv)?://)[^/@[:space:]]*@#\1***@#g'; }

file_mode() { stat -L -c '%a' "$1" 2>/dev/null || stat -L -f '%Lp' "$1" 2>/dev/null; }

# The value of the last active NAME=value line of a dotenv-style file. Nothing if the file or the line
# is missing. The value is returned to be compared, never to be printed.
env_file_value() {
  [ -r "$1" ] || return 0
  sed -n "s/^[[:space:]]*\(export[[:space:]][[:space:]]*\)\{0,1\}$2[[:space:]]*=[[:space:]]*//p" "$1" |
    tail -n 1 |
    sed -e 's/^"\(.*\)"[[:space:]]*$/\1/' -e "s/^'\(.*\)'[[:space:]]*\$/\1/" -e 's/[[:space:]][[:space:]]*#.*$//'
}

# Where does this connection string point? Prints "managed" for 127.0.0.1/localhost/::1 on MONGO_PORT
# (the replica set this script manages), "local" for this machine on another port, and "remote" for
# anything else, mongodb+srv:// included. Compared only: the string is never printed.
uri_kind() {
  local rest hostport host port
  case "$1" in mongodb+srv://*)
    printf 'remote'
    return 0
    ;;
  esac
  rest="${1#*://}"
  rest="${rest##*@}"
  hostport="${rest%%[/?]*}"
  hostport="${hostport%%,*}"
  case "$hostport" in
    '['*']:'*)
      host="${hostport%%]*}]"
      port="${hostport##*]:}"
      ;;
    '['*']')
      host="$hostport"
      port=27017
      ;;
    *:*)
      host="${hostport%%:*}"
      port="${hostport##*:}"
      ;;
    *)
      host="$hostport"
      port=27017
      ;;
  esac
  case "$host" in
    127.0.0.1 | localhost | '[::1]')
      if [ "$port" = "$MONGO_PORT" ]; then printf 'managed'; else printf 'local'; fi
      ;;
    *) printf 'remote' ;;
  esac
}

# The MONGODB_URI the API would see: the environment wins over apps/api/.env (dotenv never overrides).
# URI_KIND: none (not set anywhere) | managed | local | remote (see uri_kind).
DEFINED_URI=""
DEFINED_FROM=""
URI_KIND=none
define_uri() {
  if [ -n "${MONGODB_URI:-}" ]; then
    DEFINED_URI="$MONGODB_URI"
    DEFINED_FROM="the environment"
  else
    DEFINED_URI="$(env_file_value "$API_ENV_FILE" MONGODB_URI)"
    DEFINED_FROM="$(rel "$API_ENV_FILE")"
  fi
  URI_KIND=none
  if [ -n "$DEFINED_URI" ]; then URI_KIND="$(uri_kind "$DEFINED_URI")"; fi
}

# "MONGODB_URI in X names ...", for the notes. Never includes the value.
uri_note() {
  case "$URI_KIND" in
    remote) printf 'MONGODB_URI in %s points to a remote database' "$DEFINED_FROM" ;;
    local) printf 'MONGODB_URI in %s points to this machine, but not to port %s (MONGO_PORT)' "$DEFINED_FROM" "$MONGO_PORT" ;;
    managed) printf 'MONGODB_URI in %s points to 127.0.0.1:%s' "$DEFINED_FROM" "$MONGO_PORT" ;;
    *) printf 'MONGODB_URI is not set' ;;
  esac
}

# ---------------------------------------------------------------------------------------------
# 1. Tools

MONGOD_PATH=""
absent() { [ ! -e "$1" ] && [ ! -L "$1" ]; }
need_openssl() { absent "$API_ENV_FILE" || absent "$WEB_ENV_FILE"; }

check_tools() {
  local v out py pyv m dv cv dstate
  section "Tools"

  if have bun; then
    v="$(first_version "$(bun --version 2>&1)")"
    if [ -z "$v" ]; then
      warn "bun is installed but its version could not be read"
    elif version_ge "$v" "$MIN_BUN"; then
      ok "bun $v"
    else
      fail "bun $v is too old (need >= $MIN_BUN, older ones cannot read bun.lock). Upgrade: bun upgrade"
    fi
  else
    fail "bun not found. Install: curl -fsSL https://bun.sh/install | bash   (or: brew install oven-sh/bun/bun)"
  fi

  if have uv; then
    v="$(first_version "$(uv --version 2>&1)")"
    if [ -z "$v" ]; then
      warn "uv is installed but its version could not be read"
    elif version_ge "$v" "$MIN_UV"; then
      ok "uv $v"
    else
      fail "uv $v is too old (need >= $MIN_UV). Upgrade: uv self update   (or: brew upgrade uv)"
    fi
    py="$(uv python find ">=$MIN_PYTHON" 2>/dev/null | sed -n '1p')"
    if [ -n "$py" ] && [ -x "$py" ]; then
      pyv="$("$py" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null)"
      ok "python $pyv ($py)"
    else
      warn "no Python >= $MIN_PYTHON found: uv sync will download one (needs network)"
    fi
  else
    fail "uv not found. Install: curl -LsSf https://astral.sh/uv/install.sh | sh   (or: brew install uv)"
  fi

  if have node; then
    v="$(first_version "$(node --version 2>&1)")"
    if [ -n "$v" ] && version_ge "$v" "$MIN_NODE"; then
      ok "node $v"
    else
      fail "node ${v:-?} is too old for Next.js 16 (need >= $MIN_NODE). Install a current LTS: brew install node"
    fi
  else
    fail "node not found (Next.js runs on it even when bun starts it). Install: brew install node"
  fi

  if have openssl; then
    ok "openssl $(first_version "$(openssl version 2>&1)")"
  elif need_openssl; then
    fail "openssl not found, and it is needed to generate the secrets of a new env file"
  else
    warn "openssl not found (only needed to generate the secrets of a new env file)"
  fi

  define_uri
  m="${MONGOD_BIN:-}"
  [ -n "$m" ] || m="$(command -v mongod || true)"
  if [ -n "$m" ] && [ -x "$m" ]; then
    MONGOD_PATH="$m"
    v="$(first_version "$("$m" --version 2>/dev/null | sed -n '1p')")"
    ok "mongod ${v:-?} ($m)"
  elif [ "$URI_KIND" = remote ] || [ "$URI_KIND" = local ]; then
    ok "no mongod needed here: $(uri_note), and this script leaves that database to you"
  elif have docker; then
    out="$(mktemp "${TMPDIR:-/tmp}/setup-docker.XXXXXX")" || out=/dev/null
    TMP_FILES+=("$out")
    dv=""
    cv="$(docker compose version --short 2>/dev/null | sed -n '1p')"
    if run_timeout 5 "$out" docker version --format '{{.Server.Version}}'; then dv="$(sed -n '1p' "$out")"; fi
    if [ -n "$dv" ]; then dstate="Docker $dv is running"; else dstate="Docker is installed but its daemon is not reachable"; fi
    warn "mongod not found; $dstate${cv:+ (compose $cv)}"
    info "Use Docker for MongoDB: docker compose up -d --wait mongo, then put"
    info "MONGODB_URI=mongodb://127.0.0.1:27017/?directConnection=true in apps/api/.env."
    info "Or install mongod: brew tap mongodb/brew && brew install mongodb-community"
    info "This script starts a MongoDB only through mongod. One that already answers on port $MONGO_PORT (the"
    info "compose one) is used as it is when MONGODB_URI names it; otherwise the MongoDB and migration steps are skipped."
  else
    fail "neither mongod nor Docker found. Install one: brew tap mongodb/brew && brew install mongodb-community"
    info "or Docker Desktop / colima plus the compose plugin, then docker compose up -d --wait mongo"
  fi
}

# ---------------------------------------------------------------------------------------------
# 2. Dependencies

BUN_OK=0
UV_OK=0

# Run a command in a directory, showing what it is and letting its output through.
run_cmd() {
  local dir="$1" label="$2" rc=0
  shift 2
  printf '  %srun%s   %s\n' "$C_DIM" "$C_OFF" "$label"
  (cd "$dir" && "$@") || rc=$?
  return "$rc"
}

step_deps() {
  local out rc last
  section "Dependencies"

  case "$MODE" in
    dry)
      would "bun install    (in the repo root)"
      would "uv sync --locked    (in apps/api)"
      ;;
    check)
      if [ -d "$ROOT/node_modules" ] && [ -d "$WEB_DIR/node_modules" ]; then
        ok "node_modules is present (bun install keeps it current; this does not check that it is)"
      else
        todo "node_modules is missing: bun install"
      fi
      if [ ! -f "$API_DIR/pyproject.toml" ]; then
        fail "apps/api/pyproject.toml is missing"
      elif have uv; then
        out="$(mktemp "${TMPDIR:-/tmp}/setup-uv.XXXXXX")" || out=/dev/null
        TMP_FILES+=("$out")
        rc=0
        (cd "$API_DIR" && uv sync --locked --check) >"$out" 2>&1 || rc=$?
        last="$(sed -n '$p' "$out")"
        if [ "$rc" = 0 ]; then
          ok "apps/api/.venv matches uv.lock"
        elif grep -q -i -E "unexpected argument|unrecognized" "$out"; then
          warn "this uv has no 'uv sync --check', so the Python environment was not checked"
        elif [ -d "$API_DIR/.venv" ]; then
          todo "apps/api/.venv is out of date or uv.lock is: cd apps/api && uv sync --locked (uv says: $last)"
        else
          todo "apps/api/.venv does not exist: cd apps/api && uv sync --locked"
        fi
      fi
      ;;
    run)
      if have bun && run_cmd "$ROOT" "bun install" bun install; then
        BUN_OK=1
        ok "bun install"
      else
        fail "bun install failed"
      fi
      if have uv && run_cmd "$API_DIR" "uv sync --locked" uv sync --locked; then
        UV_OK=1
        ok "uv sync --locked"
      else
        fail "uv sync failed"
        info "If uv says the lockfile needs to be updated, uv.lock and pyproject.toml disagree:"
        info "run \`cd apps/api && uv lock\` and commit the result."
      fi
      ;;
  esac
}

# ---------------------------------------------------------------------------------------------
# 3. Env files

# Names a dotenv-style file sets (NAME=) or documents in a comment (# NAME=, or # A= / B= / C=).
env_names() {
  awk '
    /^[ \t]*#/ {
      s = $0
      sub(/^[ \t]*#[ \t]*/, "", s)
      while (match(s, /^[A-Z][A-Z0-9_]*[ \t]*=/)) {
        name = substr(s, 1, RLENGTH)
        sub(/[ \t]*=$/, "", name)
        print name
        s = substr(s, RLENGTH + 1)
        i = index(s, " / ")
        if (i == 0) break
        s = substr(s, i + 3)
      }
      next
    }
    /^[ \t]*(export[ \t]+)?[A-Za-z_][A-Za-z0-9_]*[ \t]*=/ {
      name = $0
      sub(/^[ \t]*(export[ \t]+)?/, "", name)
      sub(/[ \t]*=.*$/, "", name)
      print name
    }
  ' "$1" | LC_ALL=C sort -u
}

# Names whose last active definition in the file has an empty value.
env_blank_names() {
  awk '
    BEGIN { sq = sprintf("%c", 39) }
    /^[ \t]*(export[ \t]+)?[A-Za-z_][A-Za-z0-9_]*[ \t]*=/ {
      line = $0
      sub(/^[ \t]*(export[ \t]+)?/, "", line)
      name = line
      sub(/[ \t]*=.*$/, "", name)
      val = line
      sub(/^[^=]*=[ \t]*/, "", val)
      sub(/[ \t]+#.*$/, "", val)
      sub(/[ \t]+$/, "", val)
      blank[name] = (val == "" || val == "\"\"" || val == sq sq) ? 1 : 0
    }
    END { for (n in blank) if (blank[n]) print n }
  ' "$1" | LC_ALL=C sort -u
}

# What a key is for, for the keys a person has to supply.
key_hint() {
  case "$1:$2" in
    api:OPENAI_API_KEY) printf 'the voice agent runs as a mock until it is set' ;;
    web:MONGODB_URI) printf 'the waitlist form cannot save sign-ups until it is set' ;;
    web:WAITLIST_IP_SALT) printf 'required when NODE_ENV=production' ;;
  esac
}

# A value for a key that setup generates. Status 1 if openssl misbehaves. Printed to stdout only.
gen_secret() {
  local v
  case "$1" in
    fernet)
      v="$(openssl rand -base64 32 2>/dev/null | tr '+/' '-_')"
      printf '%s\n' "$v" | grep -Eq '^[A-Za-z0-9_-]{43}=$' || return 1
      ;;
    hex)
      v="$(openssl rand -hex 32 2>/dev/null)"
      printf '%s\n' "$v" | grep -Eq '^[0-9a-f]{64}$' || return 1
      ;;
    *) return 1 ;;
  esac
  printf '%s' "$v"
}

# fill_key FILE KEY: set KEY in FILE to $FILL_VALUE (from the environment, so it is not in any argv).
# The first line that sets or documents KEY (`KEY=`, `# KEY=`) is replaced; if there is none, a line
# is appended. FILE is rewritten through a temporary file next to it.
fill_key() {
  local file="$1" key="$2" tmp
  tmp="$(mktemp "$file.XXXXXX")" || return 1
  TMP_FILES+=("$tmp")
  FILL_KEY="$key" awk '
    BEGIN { key = ENVIRON["FILL_KEY"]; val = ENVIRON["FILL_VALUE"]; done = 0 }
    {
      if (!done && match($0, "^[ \t]*#?[ \t]*(export[ \t]+)?" key "[ \t]*=")) {
        print key "=" val
        done = 1
        next
      }
      print
    }
    END { if (!done) print key "=" val }
  ' "$file" >"$tmp" || {
    rm -f "$tmp"
    return 1
  }
  mv "$tmp" "$file" || {
    rm -f "$tmp"
    return 1
  }
}

# Create an env file from its template, with a generated value for one key. Runs in a subshell with
# umask 077. Never replaces an existing file. Prints nothing but its own messages; the value stays
# in a variable and in the environment of one awk process.
create_env_file() {
  local target="$1" example="$2" key="$3" kind="$4"
  (
    umask 077
    dir="$(dirname "$target")"
    [ -d "$dir" ] || {
      echo "directory $dir does not exist"
      exit 1
    }
    FILL_VALUE="$(gen_secret "$kind")" || {
      echo "openssl could not generate a value for $key"
      exit 1
    }
    export FILL_VALUE
    tmp="$(mktemp "$dir/.env-new.XXXXXX")" || exit 1
    trap 'rm -f "$tmp"' EXIT
    cat "$example" >"$tmp" || exit 1
    fill_key "$tmp" "$key" || {
      echo "could not set $key in the new file"
      exit 1
    }
    chmod 600 "$tmp"
    if [ -e "$target" ] || [ -L "$target" ]; then
      echo "$target appeared while this ran: left alone"
      exit 3
    fi
    mv -n "$tmp" "$target" 2>/dev/null
    if [ -e "$tmp" ]; then
      echo "$target appeared while this ran: left alone"
      exit 3
    fi
    chmod 600 "$target"
  )
}

# Print a name list wrapped under the current step.
print_names() {
  { printf '%s ' "$@" && printf '\n'; } | fold -s -w 86 | sed -e 's/[[:space:]]*$//' -e 's/^/          /'
}

# What an existing (or just created) env file lacks, compared with its template. Key names only.
# $1 api|web  $2 file  $3 template  $4 "all" or "blank-only"
report_env() {
  local which="$1" file="$2" example="$3" scope="$4" name hint line
  local missing=() blank=()
  if [ "$scope" = all ] && [ -f "$example" ]; then
    while IFS= read -r name; do
      [ -n "$name" ] && missing+=("$name")
    done < <(LC_ALL=C comm -23 <(env_names "$example") <(env_names "$file"))
  fi
  if [ -f "$example" ]; then
    while IFS= read -r name; do
      [ -n "$name" ] && blank+=("$name")
    done < <(LC_ALL=C comm -12 <(env_blank_names "$example") <(env_blank_names "$file"))
  fi
  if [ "${#missing[@]}" -gt 0 ]; then
    info "documented in $(rel "$example") but not in the file (optional unless noted there):"
    print_names "${missing[@]}"
  fi
  for name in ${blank[@]+"${blank[@]}"}; do
    hint="$(key_hint "$which" "$name")"
    line="$(rel "$file"): $name"
    if [ -n "$hint" ]; then
      info "empty in the file: $name ($hint)"
      line="$line ($hint)"
    else
      info "empty in the file: $name"
    fi
    NEEDS+=("$line")
  done
}

# $1 api|web  $2 target  $3 template  $4 key generated in a new file  $5 how
env_step() {
  local which="$1" target="$2" example="$3" genkey="$4" kind="$5" t e mode msg rc
  t="$(rel "$target")"
  e="$(rel "$example")"

  if [ -e "$target" ] || [ -L "$target" ]; then
    if [ ! -f "$target" ] || [ ! -r "$target" ]; then
      warn "$t exists but is not a readable file (a dangling symlink, a directory or a permission problem): left as it is, contents not checked"
      return 0
    fi
    ok "$t exists: left as it is"
    mode="$(file_mode "$target")"
    case "$mode" in
      '' | 600 | 400) ;;
      *) warn "$t has mode $mode, so other users may read it. Tighten it: chmod 600 $t" ;;
    esac
    if [ -f "$example" ]; then report_env "$which" "$target" "$example" all; fi
    return 0
  fi
  if [ ! -f "$example" ]; then
    fail "$t does not exist and its template $e is missing"
    return 0
  fi
  case "$MODE" in
    check) todo "$t does not exist: setup creates it from $e" ;;
    dry) would "create $t from $e (mode 600), with a generated $genkey" ;;
    run)
      rc=0
      msg="$(create_env_file "$target" "$example" "$genkey" "$kind" 2>&1)" || rc=$?
      if [ "$rc" = 0 ]; then
        ok "created $t from $e (mode 600), with a generated $genkey"
        report_env "$which" "$target" "$example" blank-only
      elif [ "$rc" = 3 ]; then
        warn "$msg"
      else
        fail "could not create $t: ${msg:-unknown error}"
      fi
      ;;
  esac
}

step_env() {
  section "Env files"
  env_step api "$API_ENV_FILE" "$API_ENV_EXAMPLE" SECRETS_KEY fernet
  env_step web "$WEB_ENV_FILE" "$WEB_ENV_EXAMPLE" WAITLIST_IP_SALT hex
  if [ "$MODE" != run ] && absent "$API_ENV_FILE"; then
    info "(a new apps/api/.env has no OPENAI_API_KEY: the voice agent runs as a mock until you add one)"
  fi
}

# ---------------------------------------------------------------------------------------------
# 4. MongoDB

MONGO_READY=0 # a database this script started, or found on MONGO_PORT and was told to use

# Who listens on a TCP port, on one line. Empty when nobody does or lsof cannot tell.
holders_of() {
  have lsof || return 0
  lsof -nP -iTCP:"$1" -sTCP:LISTEN 2>/dev/null |
    awk 'NR > 1 { print $1 " (pid " $2 ", user " $3 ")" }' | sort -u | paste -s -d ';' - | sed 's/;/; /g'
}

step_mongo() {
  local rc=0 holders where st running_port
  section "MongoDB"
  define_uri
  where="127.0.0.1:$MONGO_PORT"

  case "$URI_KIND" in
    remote | local)
      skip "$(uri_note): no replica set is started (scripts/dev-mongo.sh manages $where)"
      return 0
      ;;
  esac
  if [ ! -f "$DEV_MONGO" ]; then
    fail "scripts/dev-mongo.sh is missing"
    return 0
  fi

  st="$(PORT="$MONGO_PORT" DATA_DIR="$MONGO_DATA_DIR" bash "$DEV_MONGO" status 2>&1)" || rc=$?
  case "$rc" in
    0)
      # status reports the port the running mongod really has, which is not MONGO_PORT when this data
      # directory was started with another PORT.
      running_port="$(printf '%s\n' "$st" | sed -n 's/.* port=\([0-9][0-9]*\) .*/\1/p' | sed -n '1p')"
      if [ -n "$running_port" ] && [ "$running_port" != "$MONGO_PORT" ]; then
        fail "the replica set in $(rel "$MONGO_DATA_DIR") is running on port $running_port, not on MONGO_PORT=$MONGO_PORT"
        info "Use MONGO_PORT=$running_port, or stop it first: bun run dev:mongo stop"
      else
        MONGO_READY=1
        ok "a replica set is already running on $where (stop it with: bun run dev:mongo stop)"
      fi
      ;;
    1 | 3)
      if [ "$rc" = 1 ] && [ -z "$MONGOD_PATH" ]; then
        skip "no mongod to start a replica set with (see the note under Tools)"
        return 0
      fi
      case "$MODE" in
        check)
          if [ "$rc" = 3 ]; then
            warn "mongod is running on $where but is not PRIMARY yet"
          else
            skip "not running on $where: setup and scripts/dev.sh start it when needed"
          fi
          ;;
        dry)
          would "scripts/dev-mongo.sh start    (replica set rs0 on $where, data in $(rel "$MONGO_DATA_DIR"))"
          MONGO_READY=1
          ;;
        run)
          printf '  %srun%s   scripts/dev-mongo.sh start\n' "$C_DIM" "$C_OFF"
          if PORT="$MONGO_PORT" DATA_DIR="$MONGO_DATA_DIR" bash "$DEV_MONGO" start; then
            MONGO_READY=1
            ok "replica set ready on $where (stop it with: bun run dev:mongo stop)"
          else
            fail "scripts/dev-mongo.sh start failed (its output is above)"
          fi
          ;;
      esac
      ;;
    2)
      holders="$(holders_of "$MONGO_PORT")"
      if [ "$URI_KIND" = managed ]; then
        MONGO_READY=1
        ok "something already answers on $where (${holders:-not visible to lsof}): using it, as MONGODB_URI says"
      else
        fail "port $MONGO_PORT is held by something that is not this script's mongod: ${holders:-not visible to lsof}"
        info "If that is a compose mongo, put MONGODB_URI=mongodb://127.0.0.1:$MONGO_PORT/?directConnection=true in apps/api/.env."
        info "Otherwise use another port: MONGO_PORT=$((MONGO_PORT + 1)) bash scripts/setup.sh"
      fi
      ;;
    *) fail "scripts/dev-mongo.sh status failed (exit $rc)" ;;
  esac
}

# ---------------------------------------------------------------------------------------------
# 5. SDK bundle

step_sdk() {
  local built=0
  section "SDK bundle"
  if [ -s "$SDK_DIR/loader.js" ] && [ -s "$SDK_DIR/session.js" ]; then built=1; fi
  if [ "$SKIP_SDK" = 1 ]; then
    skip "--skip-sdk (the bundle in apps/web/public/sdk is $([ "$built" = 1 ] && echo present || echo 'not built'))"
    return 0
  fi
  case "$MODE" in
    check)
      if [ "$built" = 1 ]; then
        ok "apps/web/public/sdk is built (loader.js, session.js)"
      else
        todo "apps/web/public/sdk is not built, so /demo cannot load the SDK: bun run build:sdk"
      fi
      ;;
    dry) would "bun run build:sdk    (writes apps/web/public/sdk)" ;;
    run)
      if [ "$BUN_OK" != 1 ]; then
        skip "needs a successful bun install"
      elif run_cmd "$ROOT" "bun run build:sdk" bun run build:sdk; then
        ok "bun run build:sdk"
      else
        fail "bun run build:sdk failed"
      fi
      ;;
  esac
}

# ---------------------------------------------------------------------------------------------
# 6. Migrations

step_migrate() {
  local app_env out rc=0 envargs=() shown target
  section "Migrations"

  define_uri
  if [ "$URI_KIND" = remote ]; then
    skip "$(uri_note): this script never migrates a remote database."
    info "When you mean to: cd apps/api && uv run python -m app.cli migrate"
    return 0
  fi
  app_env="${APP_ENV:-}"
  [ -n "$app_env" ] || app_env="$(env_file_value "$API_ENV_FILE" APP_ENV)"
  app_env="$(printf '%s' "${app_env:-development}" | tr '[:upper:]' '[:lower:]')"
  case "$app_env" in
    development | test) ;;
    *)
      skip "APP_ENV is '$app_env', not development: this script does not migrate it"
      return 0
      ;;
  esac
  if [ ! -f "$API_DIR/app/cli.py" ] && [ ! -f "$API_DIR/app/cli/__main__.py" ]; then
    skip "apps/api/app/cli.py is not in this checkout, so there is no migrate command to run yet"
    return 0
  fi
  if [ "$MODE" = check ]; then
    skip "not checked here (it needs a database connection). Setup applies pending migrations; running it twice is safe."
    return 0
  fi
  if [ "$MODE" = run ] && [ "$UV_OK" != 1 ]; then
    skip "needs a successful uv sync"
    return 0
  fi
  if [ "$URI_KIND" != local ] && [ "$MONGO_READY" != 1 ]; then
    skip "needs the local MongoDB (see above)"
    return 0
  fi
  if [ "$MODE" = dry ]; then
    target="the local replica set"
    if [ "$URI_KIND" = local ]; then target="the database MONGODB_URI names"; fi
    would "cd apps/api && uv run --no-sync python -m app.cli migrate    (against $target)"
    return 0
  fi

  if [ "$URI_KIND" = none ]; then envargs=("MONGODB_URI=$LOCAL_URI"); fi
  out="$(mktemp "${TMPDIR:-/tmp}/setup-migrate.XXXXXX")" || {
    fail "cannot create a temporary file"
    return 0
  }
  TMP_FILES+=("$out")
  printf '  %srun%s   cd apps/api && uv run --no-sync python -m app.cli migrate\n' "$C_DIM" "$C_OFF"
  (cd "$API_DIR" && env ${envargs[@]+"${envargs[@]}"} uv run --no-sync python -m app.cli migrate) >"$out" 2>&1 || rc=$?
  shown="$(redact <"$out" | tail -n 8 | sed 's/^/        /')"
  if [ "$rc" = 0 ]; then
    ok "migrations are up to date"
    [ -z "$shown" ] || printf '%s\n' "$shown"
  elif grep -q -E "No module named '?app\.cli|No such command|invalid choice: '?migrate" "$out"; then
    warn "the operator CLI in this checkout has no 'migrate' command yet: skipped"
    [ -z "$shown" ] || printf '%s\n' "$shown"
  else
    fail "migrate failed (exit $rc). Last output:"
    [ -z "$shown" ] || printf '%s\n' "$shown"
    info "Check the database with: bun run check:env -- --connect"
  fi
}

# ---------------------------------------------------------------------------------------------
# Main

print_needs() {
  local n
  if [ "${#NEEDS[@]}" -gt 0 ]; then
    printf '\nStill to supply (key names only; the files are gitignored):\n'
    for n in "${NEEDS[@]}"; do printf '  %s\n' "$n"; done
  fi
}

summary() {
  printf '\n'
  case "$MODE" in
    check)
      if [ "$FAILS" = 0 ] && [ "$TODOS" = 0 ]; then
        printf '%sready%s: nothing is left to set up.\n' "$C_OK" "$C_OFF"
        print_needs
        return 0
      fi
      printf '%snot ready%s: %s problem(s), %s thing(s) to do. Run: bash scripts/setup.sh\n' "$C_BAD" "$C_OFF" "$FAILS" "$TODOS"
      print_needs
      return 1
      ;;
    dry)
      printf 'dry run: nothing was changed.\n'
      [ "$FAILS" = 0 ] || printf 'A real run would stop at the FAIL lines above.\n'
      print_needs
      [ "$FAILS" = 0 ]
      return
      ;;
  esac
  if [ "$FAILS" != 0 ]; then
    printf '%sfinished with %s failure(s)%s: see the FAIL lines above. Fix them and run this again.\n' "$C_BAD" "$FAILS" "$C_OFF"
    print_needs
    return 1
  fi
  printf '%sdone%s.\n' "$C_OK" "$C_OFF"
  print_needs
  printf '\nNext:\n'
  printf '  bun run dev:all      MongoDB, API on :8000 and web on :3000, one terminal (Ctrl-C stops them)\n'
  printf '  bun run check:env    validate the env files (add -- --connect to reach the database)\n'
  return 0
}

case "$MODE" in
  check) printf 'setup: checking %s (nothing is changed)\n' "$ROOT" ;;
  dry) printf 'setup: dry run in %s (nothing is changed)\n' "$ROOT" ;;
  *) printf 'setup: %s\n' "$ROOT" ;;
esac

check_tools
if [ "$MODE" = run ] && [ "$FAILS" != 0 ]; then
  printf '\nsetup: a required tool is missing: nothing was changed.\n'
  exit 1
fi
step_deps
step_env
step_mongo
step_sdk
step_migrate
summary
exit $?
