#!/usr/bin/env bash
# The whole local stack with one command: MongoDB replica set, API (uvicorn --reload), web (next dev).
# Each part's output is prefixed (mongo | api | web | dev). Ctrl-C stops what this run started.
#
#   scripts/dev.sh                start what is needed
#   scripts/dev.sh --dry-run      check everything, print what would run, start nothing
#
# Before it starts anything it checks that the API port and the web port are free, and that no Next
# dev server already runs for apps/web (Next allows one per directory). If any check fails it says
# what holds the port, starts nothing, stops nothing and exits 1. It never signals a process it did
# not start: on Ctrl-C it stops the API and web trees it launched, and the replica set only when this
# run is the one that started it.
#
# MONGODB_URI. The API reads it from the environment or from apps/api/.env. If neither sets it, this
# script gives the API the local replica set's URI (for the API process only). If one does and it
# points somewhere else (Atlas, a compose mongo on another port), no local replica set is started.
#
# Environment (all optional):
#   API_PORT        default 8000
#   WEB_PORT        default 3000   (the dev project only allows the origins http://localhost:3000
#                                   and http://127.0.0.1:3000, see apps/api/app/projects.py)
#   MONGO_PORT      default 27017
#   MONGO_DATA_DIR  default <repo>/.data/mongo
#   API_ENV_FILE    default <repo>/apps/api/.env. Only searched for a MONGODB_URI line, never printed.
#   MONGOD_BIN, MONGOSH_BIN, WAIT_SECS, WT_CACHE_GB are passed through to scripts/dev-mongo.sh.
#
# Exit codes: 0 stopped by Ctrl-C or --dry-run found nothing wrong, 1 refused or something died,
# 2 bad usage.

# shellcheck disable=SC2329
# (shellcheck 0.11 reports the functions the EXIT trap runs, cleanup and what it calls, as "never
# invoked" once the script ends in `exit`. They are invoked: see `trap cleanup EXIT` below.)
set -u
set -o pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"
MONGO_PORT="${MONGO_PORT:-27017}"
MONGO_DATA_DIR="${MONGO_DATA_DIR:-$ROOT/.data/mongo}"
API_ENV_FILE="${API_ENV_FILE:-$ROOT/apps/api/.env}"
DEV_MONGO="$ROOT/scripts/dev-mongo.sh"
NEXT_LOCK="$ROOT/apps/web/.next/dev/lock"

DRY_RUN=0
WANT_API=1
WANT_WEB=1
MONGO_MODE=auto # auto | on | off
KEEP_MONGO=0

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  C_DEV=$'\033[1;37m' C_MONGO=$'\033[1;32m' C_API=$'\033[1;36m' C_WEB=$'\033[1;35m' C_OFF=$'\033[0m'
else
  C_DEV='' C_MONGO='' C_API='' C_WEB='' C_OFF=''
fi

# fd 3 is this script's own error channel. Shutdown mutes stderr (see cleanup) so that bash does not
# print "Terminated: 15 ( cd ... )" for every service our SIGTERM ends, and err still gets through.
exec 3>&2
err() { printf 'dev: %s\n' "$*" >&3; }
log() { printf '%s%-5s%s| %s\n' "$C_DEV" dev "$C_OFF" "$*"; }

usage() {
  cat <<'EOF'
usage: scripts/dev.sh [options]

Starts the local MongoDB replica set, the API (uvicorn --reload) and the web app (next dev), with
each one's output prefixed. Ctrl-C stops what this run started.

  --dry-run     check everything and print what would run; start nothing
  --no-api      do not start the API (you run it yourself)
  --no-web      do not start the web app
  --no-mongo    do not start MongoDB (the API's MONGODB_URI must point at one)
  --mongo       start the local replica set even if MONGODB_URI points elsewhere
  --keep-mongo  leave the replica set running on exit (default: stop it if this run started it)
  -h, --help    this text

environment: API_PORT (8000), WEB_PORT (3000), MONGO_PORT (27017), MONGO_DATA_DIR, API_ENV_FILE,
and MONGOD_BIN, MONGOSH_BIN, WAIT_SECS, WT_CACHE_GB for scripts/dev-mongo.sh. See the file header.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --no-api) WANT_API=0 ;;
    --no-web) WANT_WEB=0 ;;
    --no-mongo) MONGO_MODE=off ;;
    --mongo) MONGO_MODE=on ;;
    --keep-mongo) KEEP_MONGO=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      err "unknown option: $1"
      usage >&2
      exit 2
      ;;
  esac
  shift
done

for var in API_PORT WEB_PORT MONGO_PORT; do
  value="${!var}"
  case "$value" in '' | *[!0-9]*)
    err "$var must be a number, got '$value'"
    exit 2
    ;;
  esac
  if [ "$value" -lt 1024 ] || [ "$value" -gt 65535 ]; then
    err "$var must be between 1024 and 65535, got $value"
    exit 2
  fi
done
if [ "$WANT_API" = 1 ] && [ "$WANT_WEB" = 1 ] && [ "$API_PORT" = "$WEB_PORT" ]; then
  err "API_PORT and WEB_PORT are both $API_PORT"
  exit 2
fi
if [ "$WANT_API" = 0 ] && [ "$WANT_WEB" = 0 ] && [ "$MONGO_MODE" = off ]; then
  err "nothing to start: --no-api --no-web --no-mongo together"
  exit 2
fi

# ---------------------------------------------------------------------------------------------
# Looking at the machine

# One line per process listening on a TCP port: "name (pid N, user U)". Empty when nothing listens
# (or lsof cannot see it, which is the case for another user's process).
port_listeners() {
  command -v lsof >/dev/null 2>&1 || return 0
  lsof -nP -iTCP:"$1" -sTCP:LISTEN 2>/dev/null |
    awk 'NR > 1 { print $1 " (pid " $2 ", user " $3 ")" }' | sort -u
}

port_open() {
  if [ -n "$(port_listeners "$1")" ]; then return 0; fi
  if command -v nc >/dev/null 2>&1; then
    nc -z 127.0.0.1 "$1" >/dev/null 2>&1
    return
  fi
  (exec 3<>"/dev/tcp/127.0.0.1/$1") >/dev/null 2>&1
}

cmdline_of() { ps -ww -p "$1" -o command= 2>/dev/null || true; }

alive() { kill -0 "$1" 2>/dev/null; }

# The value of the last active NAME=value line in a dotenv-style file. Nothing when the file or the
# line is missing. The value is returned to be compared, never to be printed.
env_file_value() {
  [ -r "$1" ] || return 0
  sed -n "s/^[[:space:]]*\(export[[:space:]][[:space:]]*\)\{0,1\}$2[[:space:]]*=[[:space:]]*//p" "$1" |
    tail -n 1 |
    sed -e 's/^"\(.*\)"[[:space:]]*$/\1/' -e "s/^'\(.*\)'[[:space:]]*\$/\1/" -e 's/[[:space:]][[:space:]]*#.*$//'
}

# Does this connection string name 127.0.0.1 or localhost on MONGO_PORT? Compared only, never printed.
uri_targets_local_mongo() {
  local rest hostport host port
  rest="${1#*://}"
  rest="${rest##*@}"
  hostport="${rest%%[/?]*}"
  hostport="${hostport%%,*}"
  host="${hostport%%:*}"
  case "$hostport" in *:*) port="${hostport##*:}" ;; *) port=27017 ;; esac
  case "$host" in
    127.0.0.1 | localhost) [ "$port" = "$MONGO_PORT" ] ;;
    *) return 1 ;;
  esac
}

# Every child, grandchild, ... of the given pids, one per line.
descendants() {
  ps -axo pid=,ppid= | awk -v roots="$*" '
    BEGIN { n = split(roots, r, " "); for (i = 1; i <= n; i++) mark[r[i]] = 1 }
    { pid[NR] = $1; ppid[NR] = $2 }
    END {
      do {
        added = 0
        for (i = 1; i <= NR; i++)
          if ((ppid[i] in mark) && !(pid[i] in mark)) { mark[pid[i]] = 1; print pid[i]; added = 1 }
      } while (added)
    }'
}

# ---------------------------------------------------------------------------------------------
# Preflight: find every reason not to start, change nothing

PROBLEMS=0
problem() {
  PROBLEMS=$((PROBLEMS + 1))
  err "$*"
}

# check_port <what> <var name> <port> <the flag that skips it>
check_port() {
  local what="$1" var="$2" port="$3" skip="$4" holders
  port_open "$port" || return 0
  holders="$(port_listeners "$port")"
  problem "port $port ($var, the $what) is already in use by:"
  if [ -n "$holders" ]; then
    printf '%s\n' "$holders" | sed 's/^/dev:   /' >&3
  else
    err "  something accepts connections there that lsof cannot see (another user's process?)"
  fi
  err "  If that is your own $what, leave it running and use $skip. Otherwise free the port or pick another: $var=$((port + 100)) scripts/dev.sh"
}

check_next_lock() {
  local pid url
  [ -f "$NEXT_LOCK" ] || return 0
  pid="$(sed -n 's/.*"pid"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p' "$NEXT_LOCK" | head -n 1)"
  [ -n "$pid" ] || return 0
  alive "$pid" || return 0 # a stale lock: Next copes with it
  case "$(cmdline_of "$pid")" in *next* | *node* | *bun*) ;; *) return 0 ;; esac
  url="$(sed -n 's/.*"appUrl"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$NEXT_LOCK" | head -n 1)"
  problem "a Next dev server already runs for apps/web (pid $pid${url:+, $url}). Next allows one per directory."
  err "  Leave it running and use --no-web, or stop it yourself first."
}

check_tools() {
  if [ "$WANT_API" = 1 ] && ! command -v uv >/dev/null 2>&1; then
    problem "uv not found. Install it: brew install uv   (https://docs.astral.sh/uv/)"
  fi
  if [ "$WANT_WEB" = 1 ]; then
    if ! command -v bun >/dev/null 2>&1; then
      problem "bun not found. Install it: brew install oven-sh/bun/bun   (https://bun.sh)"
    elif [ ! -d "$ROOT/node_modules" ]; then
      problem "node_modules is missing. Run: bun install   (or bun run setup)"
    fi
  fi
}

MONGO_ACTION=skip # skip | start | reuse | borrow
MONGO_NOTE=""
EXPORT_URI=0
DEFINED_URI=""
DEFINED_FROM=""

decide_mongo() {
  local rc=0 local_uri=0 holders mongod
  if [ "$MONGO_MODE" = off ]; then
    MONGO_NOTE="skipped (--no-mongo)"
    return 0
  fi
  if [ -n "${MONGODB_URI:-}" ]; then
    DEFINED_URI="$MONGODB_URI"
    DEFINED_FROM="the environment"
  else
    DEFINED_URI="$(env_file_value "$API_ENV_FILE" MONGODB_URI)"
    DEFINED_FROM="${API_ENV_FILE#"$ROOT"/}"
  fi
  if [ -n "$DEFINED_URI" ] && uri_targets_local_mongo "$DEFINED_URI"; then local_uri=1; fi

  if [ "$MONGO_MODE" = auto ] && [ -n "$DEFINED_URI" ] && [ "$local_uri" = 0 ]; then
    MONGO_NOTE="skipped: MONGODB_URI in $DEFINED_FROM points somewhere else (--mongo starts it anyway)"
    return 0
  fi
  if [ ! -f "$DEV_MONGO" ]; then
    problem "scripts/dev-mongo.sh is missing"
    return 0
  fi
  PORT="$MONGO_PORT" DATA_DIR="$MONGO_DATA_DIR" bash "$DEV_MONGO" status >/dev/null 2>&1 || rc=$?
  case "$rc" in
    0 | 3)
      MONGO_ACTION=reuse
      MONGO_NOTE="already running on 127.0.0.1:$MONGO_PORT: checked, and left running on exit"
      ;;
    1)
      MONGO_ACTION=start
      MONGO_NOTE="will start a replica set on 127.0.0.1:$MONGO_PORT (data in ${MONGO_DATA_DIR#"$ROOT"/})"
      mongod="${MONGOD_BIN:-}"
      [ -n "$mongod" ] || mongod="$(command -v mongod || true)"
      if [ -z "$mongod" ] || [ ! -x "$mongod" ]; then
        problem "mongod was not found. Install it: brew tap mongodb/brew && brew install mongodb-community"
        err "  or run MongoDB in Docker (docker compose up -d --wait mongo), put"
        err "  MONGODB_URI=mongodb://127.0.0.1:27017/?directConnection=true in apps/api/.env, and run this again."
      fi
      ;;
    2)
      holders="$(port_listeners "$MONGO_PORT")"
      if [ "$MONGO_MODE" = auto ] && [ "$local_uri" = 1 ]; then
        MONGO_ACTION=borrow
        MONGO_NOTE="port $MONGO_PORT already answers (${holders:-not visible to lsof}): using it, as MONGODB_URI says"
      else
        problem "port $MONGO_PORT (MONGO_PORT, MongoDB) is already in use, and not by this script's mongod:"
        if [ -n "$holders" ]; then
          printf '%s\n' "$holders" | sed 's/^/dev:   /' >&3
        else
          err "  something accepts connections there that lsof cannot see"
        fi
        err "  If that is a compose mongo, put MONGODB_URI=mongodb://127.0.0.1:$MONGO_PORT/?directConnection=true in apps/api/.env."
        err "  Otherwise pick another port: MONGO_PORT=$((MONGO_PORT + 1)) scripts/dev.sh, or use --no-mongo."
      fi
      ;;
    *) problem "scripts/dev-mongo.sh status failed (exit $rc)" ;;
  esac
  if [ -z "$DEFINED_URI" ]; then EXPORT_URI=1; fi
}

preflight() {
  if [ "$WANT_API" = 1 ]; then check_port API API_PORT "$API_PORT" --no-api; fi
  if [ "$WANT_WEB" = 1 ]; then
    check_port "web app" WEB_PORT "$WEB_PORT" --no-web
    check_next_lock
  fi
  check_tools
  decide_mongo
}

# The commands, in one place so --dry-run prints exactly what a real run executes.
LOCAL_URI="mongodb://127.0.0.1:$MONGO_PORT/?replicaSet=rs0"
API_ARGS=(uv run uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --port "$API_PORT")
WEB_ARGS=(bun run dev)
API_ENVV=()
WEB_ENVV=("PORT=$WEB_PORT")

# What this script adds to each command's environment. Only values it computed itself are ever here,
# never one the user supplied, so printing them is safe.
build_env() {
  API_ENVV=()
  if [ "$EXPORT_URI" = 1 ]; then API_ENVV=("MONGODB_URI=$LOCAL_URI"); fi
  WEB_ENVV=("PORT=$WEB_PORT")
  if [ "$API_PORT" != 8000 ] && [ -z "${NEXT_PUBLIC_API_URL:-}" ]; then
    WEB_ENVV+=("NEXT_PUBLIC_API_URL=http://localhost:$API_PORT")
  fi
}

print_plan() {
  local api_env=""
  log "$1"
  log "  mongo  $MONGO_NOTE"
  if [ "$MONGO_ACTION" != skip ] && [ -n "$DEFINED_URI" ]; then
    log "         the API uses the MONGODB_URI from $DEFINED_FROM (its value is not shown)"
  elif [ "$MONGO_ACTION" = skip ] && [ -z "${MONGODB_URI:-}" ] && [ -z "$(env_file_value "$API_ENV_FILE" MONGODB_URI)" ]; then
    log "         the API has no MONGODB_URI: set one in the environment or in apps/api/.env"
  fi
  if [ "$WANT_API" = 1 ]; then
    if [ "${#API_ENVV[@]}" -gt 0 ]; then api_env=" ${API_ENVV[*]}"; fi
    log "  api    cd apps/api &&$api_env ${API_ARGS[*]}"
    log "         http://127.0.0.1:$API_PORT (health: /healthz)"
    if [ ! -f "$API_ENV_FILE" ]; then
      log "         note: ${API_ENV_FILE#"$ROOT"/} does not exist: the voice agent runs as a mock (bun run setup creates it)"
    fi
  else
    log "  api    not started (--no-api)"
  fi
  if [ "$WANT_WEB" = 1 ]; then
    log "  web    cd apps/web && ${WEB_ENVV[*]} ${WEB_ARGS[*]}"
    log "         http://localhost:$WEB_PORT (the demo page is /demo)"
    if [ "$WEB_PORT" != 3000 ]; then
      log "         note: the dev project only allows the origins http://localhost:3000 and http://127.0.0.1:3000,"
      log "         so the API will refuse the SDK demo on this port (apps/api/app/projects.py)"
    fi
    if [ ! -d "$ROOT/apps/web/public/sdk" ]; then
      log "         note: the SDK bundle is not built, so /demo cannot load it. Run: bun run build:sdk"
    fi
  else
    log "  web    not started (--no-web)"
  fi
}

# ---------------------------------------------------------------------------------------------
# Running things

# Reads stdin, writes every line behind a coloured tag. Ends when the service closes its output.
# It ignores Ctrl-C and the TERM that shutdown sends to the whole service tree (the readers are
# subshells of the service, so they are in that tree): a reader that died first would break the
# pipe, and a service that tried to log its goodbye would die of it instead of stopping cleanly.
prefix() {
  local tag="$1" color="$2" line
  trap '' INT TERM HUP
  while IFS= read -r line || [ -n "$line" ]; do
    printf '%s%-5s%s| %s\n' "$color" "$tag" "$C_OFF" "$line"
  done
}

API_PID=""
WEB_PID=""
MONGO_STARTED=0
CLEANED=0
SNAP_PID=()
SNAP_CMD=()
OWN_CMD="$(cmdline_of "$$")" # the output readers are forks of this script: they show the same command line

# snapshot_add PID [refresh]: remember a process with its command line. A pid that is already
# remembered keeps its entry, unless `refresh` says to read the command line again.
snapshot_add() {
  local i=0
  while [ "$i" -lt "${#SNAP_PID[@]}" ]; do
    if [ "${SNAP_PID[$i]}" = "$1" ]; then
      if [ "${2:-}" = refresh ]; then SNAP_CMD[i]="$(cmdline_of "$1")"; fi
      return 0
    fi
    i=$((i + 1))
  done
  SNAP_PID+=("$1")
  SNAP_CMD+=("$(cmdline_of "$1")")
}

# Is the remembered process still the same process (alive, same command line)? A recycled pid is not.
snap_alive() {
  alive "${SNAP_PID[$1]}" && [ "$(cmdline_of "${SNAP_PID[$1]}")" = "${SNAP_CMD[$1]}" ]
}

# Every live process under the api and web roots, the roots included, one pid per line.
tree_pids() {
  local roots=()
  if [ -n "$API_PID" ] && alive "$API_PID"; then roots+=("$API_PID"); fi
  if [ -n "$WEB_PID" ] && alive "$WEB_PID"; then roots+=("$WEB_PID"); fi
  [ "${#roots[@]}" -gt 0 ] || return 0
  printf '%s\n' "${roots[@]}"
  descendants "${roots[@]}"
}

# supervise calls this every other second, so that a root that dies first (a crash, a kill -9) cannot
# hide the children it leaves behind: shutdown still knows them.
track() {
  local pid
  while read -r pid; do
    if [ -n "$pid" ]; then snapshot_add "$pid" "${1:-}"; fi
  done < <(tree_pids)
}

stop_services() {
  local what="" i n=0 waited=0 any killed=0
  if [ -n "$API_PID" ]; then what="api"; fi
  if [ -n "$WEB_PID" ]; then what="${what:+$what and }web"; fi
  track refresh
  i=0
  while [ "$i" -lt "${#SNAP_PID[@]}" ]; do
    if snap_alive "$i"; then n=$((n + 1)); fi
    i=$((i + 1))
  done
  [ "$n" -gt 0 ] || return 0
  log "stopping $what ($n processes)"
  i=0
  while [ "$i" -lt "${#SNAP_PID[@]}" ]; do
    if snap_alive "$i"; then kill -TERM "${SNAP_PID[$i]}" 2>/dev/null || true; fi
    i=$((i + 1))
  done
  while [ "$waited" -lt 40 ]; do
    any=0
    i=0
    while [ "$i" -lt "${#SNAP_PID[@]}" ]; do
      if snap_alive "$i"; then any=1; fi
      i=$((i + 1))
    done
    [ "$any" = 1 ] || break
    sleep 0.25
    waited=$((waited + 1))
  done
  i=0
  while [ "$i" -lt "${#SNAP_PID[@]}" ]; do
    if snap_alive "$i"; then
      if [ "${SNAP_CMD[$i]}" != "$OWN_CMD" ]; then # no warning for an output reader: it is not a service
        err "pid ${SNAP_PID[$i]} did not stop within 10s after SIGTERM: sending SIGKILL (${SNAP_CMD[$i]:0:80})"
        killed=1
      fi
      kill -KILL "${SNAP_PID[$i]}" 2>/dev/null || true
    fi
    i=$((i + 1))
  done
  if [ "$killed" = 0 ]; then log "stopped"; fi
}

stop_mongo() {
  [ "$MONGO_STARTED" = 1 ] || return 0
  if [ "$KEEP_MONGO" = 1 ]; then
    log "leaving the replica set running on 127.0.0.1:$MONGO_PORT (--keep-mongo); stop it with: bun run dev:mongo stop"
    return 0
  fi
  PORT="$MONGO_PORT" DATA_DIR="$MONGO_DATA_DIR" bash "$DEV_MONGO" stop 2>&1 | prefix mongo "$C_MONGO"
}

cleanup() {
  local rc=$?
  trap '' INT TERM HUP
  exec 2>/dev/null # see the note on fd 3 at the top
  if [ "$CLEANED" = 0 ]; then
    CLEANED=1
    stop_services
    stop_mongo
  fi
  exit "$rc"
}

start_mongo() {
  local rc
  case "$MONGO_ACTION" in
    start | reuse)
      # Marked before the call: if Ctrl-C lands mid-start, cleanup still stops what may have forked.
      if [ "$MONGO_ACTION" = start ]; then MONGO_STARTED=1; fi
      PORT="$MONGO_PORT" DATA_DIR="$MONGO_DATA_DIR" bash "$DEV_MONGO" start 2>&1 | prefix mongo "$C_MONGO"
      rc="${PIPESTATUS[0]}"
      if [ "$rc" != 0 ]; then
        err "scripts/dev-mongo.sh start failed (exit $rc): nothing else was started"
        exit 1
      fi
      ;;
  esac
}

start_api() {
  (
    cd "$ROOT/apps/api" || exit 1
    exec env ${API_ENVV[@]+"${API_ENVV[@]}"} "${API_ARGS[@]}"
  ) > >(prefix api "$C_API") 2>&1 &
  API_PID=$!
}

start_web() {
  (
    cd "$ROOT/apps/web" || exit 1
    exec env "${WEB_ENVV[@]}" "${WEB_ARGS[@]}"
  ) > >(prefix web "$C_WEB") 2>&1 &
  WEB_PID=$!
}

EXIT_CODE=0

supervise() {
  local api_up=0 web_up=0 ticks=0 rc
  while :; do
    if [ "$WANT_API" = 1 ] && ! alive "$API_PID"; then
      wait "$API_PID" 2>/dev/null
      rc=$?
      log "the API exited (status $rc): stopping everything else this run started"
      EXIT_CODE=1
      return
    fi
    if [ "$WANT_WEB" = 1 ] && ! alive "$WEB_PID"; then
      wait "$WEB_PID" 2>/dev/null
      rc=$?
      log "the web app exited (status $rc): stopping everything else this run started"
      EXIT_CODE=1
      return
    fi
    if [ "$WANT_API" = 1 ] && [ "$api_up" = 0 ]; then
      if curl -fsS -o /dev/null --max-time 1 "http://127.0.0.1:$API_PORT/healthz" 2>/dev/null; then
        api_up=1
        log "api is up: http://127.0.0.1:$API_PORT"
      elif [ "$ticks" = 90 ]; then
        log "the API has not answered /healthz after 90s: read the api lines above"
      fi
    fi
    if [ "$WANT_WEB" = 1 ] && [ "$web_up" = 0 ]; then
      if port_open "$WEB_PORT"; then
        web_up=1
        log "web is up: http://localhost:$WEB_PORT"
      elif [ "$ticks" = 120 ]; then
        log "the web app is not listening on $WEB_PORT after 120s: read the web lines above"
      fi
    fi
    if [ $((ticks % 2)) = 0 ]; then track; fi
    sleep 1
    ticks=$((ticks + 1))
  done
}

# ---------------------------------------------------------------------------------------------

preflight
build_env

if [ "$PROBLEMS" -gt 0 ]; then
  err "refusing to start. Nothing was started and nothing was stopped."
  if [ "$DRY_RUN" = 1 ]; then err "(dry run: a real run would refuse in the same way)"; fi
  exit 1
fi

if [ "$DRY_RUN" = 1 ]; then
  print_plan "dry run, nothing is started. A real run would start:"
  stops=""
  if [ "$WANT_API" = 1 ]; then stops="the api tree"; fi
  if [ "$WANT_WEB" = 1 ]; then stops="${stops:+$stops, }the web tree"; fi
  if [ "$MONGO_ACTION" = start ] && [ "$KEEP_MONGO" = 0 ]; then stops="${stops:+$stops, }the replica set"; fi
  log "Ctrl-C would stop what it started: ${stops:-nothing}"
  log "dry run: all checks passed"
  exit 0
fi

trap 'exit 0' INT TERM HUP
trap cleanup EXIT

print_plan "starting:"
start_mongo

# Mongo can take a few seconds: look once more before taking the ports.
if [ "$WANT_API" = 1 ] && port_open "$API_PORT"; then
  err "port $API_PORT was taken while MongoDB started (by: $(port_listeners "$API_PORT" | tr '\n' ' '))"
  exit 1
fi
if [ "$WANT_WEB" = 1 ] && port_open "$WEB_PORT"; then
  err "port $WEB_PORT was taken while MongoDB started (by: $(port_listeners "$WEB_PORT" | tr '\n' ' '))"
  exit 1
fi

if [ "$WANT_API" = 1 ]; then start_api; fi
if [ "$WANT_WEB" = 1 ]; then start_web; fi
log "Ctrl-C stops what this run started"
supervise
exit "$EXIT_CODE"
