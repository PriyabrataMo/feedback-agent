#!/usr/bin/env bash
# A local MongoDB replica set for development, without Docker.
#
#   scripts/dev-mongo.sh start    start it (and initiate the replica set the first time)
#   scripts/dev-mongo.sh stop     stop the mongod this script started
#   scripts/dev-mongo.sh status   one line; exit 0 running + PRIMARY, 1 stopped,
#                                 2 the port is held by something else, 3 running but not PRIMARY
#   scripts/dev-mongo.sh uri      print the connection string for MONGODB_URI
#   scripts/dev-mongo.sh shell    open mongosh on it (a PyMongo prompt if mongosh is missing)
#   scripts/dev-mongo.sh reset --yes   stop it and delete its data directory
#
# The API uses multi-document transactions, and MongoDB only offers those on a replica set, so even
# a laptop needs one. This runs a single-node set named rs0 on 127.0.0.1.
#
# Environment (all optional):
#   PORT         listen port                         default 27017
#   DATA_DIR     database files                      default <repo>/.data/mongo
#                the log and pid file sit beside it: <DATA_DIR>.log and <DATA_DIR>.pid
#   MONGOD_BIN   path to mongod                      default: mongod from PATH
#   MONGOSH_BIN  path to mongosh                     default: mongosh from PATH. Set it to an empty
#                string to use the PyMongo fallback (apps/api/.venv, else `uv run --with pymongo`)
#   WAIT_SECS    how long to wait for PRIMARY        default 30
#   WT_CACHE_GB  WiredTiger cache cap, in GB         default 0.5
#
# Safe to run twice: `start` on a running instance only checks it. It never touches a mongod it did
# not start: if the port is taken by anything else it says what and stops.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-27017}"
DATA_DIR="${DATA_DIR:-$ROOT/.data/mongo}"
SET_NAME="rs0"
WAIT_SECS="${WAIT_SECS:-30}"
WT_CACHE_GB="${WT_CACHE_GB:-0.5}"

err() { printf 'dev-mongo: %s\n' "$*" >&2; }
die() { err "$*"; exit 1; }
say() { printf '%s\n' "$*"; }

usage() {
  cat <<'EOF'
usage: scripts/dev-mongo.sh start | stop | status | reset --yes | shell | uri

  start        start a single-node replica set (rs0) on 127.0.0.1:${PORT:-27017}
  stop         stop the mongod this script started
  status       exit 0 running and PRIMARY, 1 stopped, 2 port held by something else, 3 not PRIMARY
  reset --yes  stop it and delete its data directory (only this script's DATA_DIR)
  shell        open mongosh on it
  uri          print the MONGODB_URI to use

environment: PORT, DATA_DIR, MONGOD_BIN, MONGOSH_BIN, WAIT_SECS, WT_CACHE_GB (see the file header)
EOF
}

# ---------------------------------------------------------------------------------------------
# Inputs

case "$PORT" in '' | *[!0-9]*) die "PORT must be a number, got '$PORT'" ;; esac
[ "$PORT" -ge 1024 ] && [ "$PORT" -le 65535 ] || die "PORT must be between 1024 and 65535, got $PORT"
case "$WAIT_SECS" in '' | *[!0-9]*) die "WAIT_SECS must be a whole number of seconds, got '$WAIT_SECS'" ;; esac

while [ "${#DATA_DIR}" -gt 1 ] && [ "${DATA_DIR%/}" != "$DATA_DIR" ]; do DATA_DIR="${DATA_DIR%/}"; done
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$PWD/$DATA_DIR" ;; esac
PID_FILE="$DATA_DIR.pid"
LOG_FILE="$DATA_DIR.log"

if [ "${MONGOSH_BIN+set}" = set ]; then
  MONGOSH="$MONGOSH_BIN"
else
  MONGOSH="$(command -v mongosh || true)"
fi
if [ -n "$MONGOSH" ] && [ ! -x "$MONGOSH" ]; then die "MONGOSH_BIN is not executable: $MONGOSH"; fi

DM_PORT="$PORT"
DM_SET="$SET_NAME"
DM_WAIT="$WAIT_SECS"
export DM_PORT DM_SET DM_WAIT

uri() { printf 'mongodb://127.0.0.1:%s/?replicaSet=%s' "$PORT" "$SET_NAME"; }
direct_uri() { printf 'mongodb://127.0.0.1:%s/?directConnection=true' "$PORT"; }

# ---------------------------------------------------------------------------------------------
# Finding things

# Sets MONGOD to the mongod to run, or exits with an explanation.
resolve_mongod() {
  if [ -n "${MONGOD_BIN:-}" ]; then
    MONGOD="$MONGOD_BIN"
    [ -x "$MONGOD" ] || die "MONGOD_BIN is set but is not an executable file: $MONGOD"
  else
    MONGOD="$(command -v mongod || true)"
    if [ -z "$MONGOD" ]; then
      missing_mongod
      exit 1
    fi
  fi
}

missing_mongod() {
  err "mongod was not found on PATH."
  err "  macOS:  brew tap mongodb/brew && brew install mongodb-community"
  err "  other:  https://www.mongodb.com/docs/manual/installation/"
  err "  or set MONGOD_BIN=/path/to/mongod, or use Docker instead:"
  err "          docker compose up -d --wait mongo"
  err "          MONGODB_URI=mongodb://127.0.0.1:27017/?directConnection=true"
}

# One line per process listening on a TCP port: "name (pid N, user U)". Empty when nothing listens,
# or when lsof is not installed.
port_listeners() {
  command -v lsof >/dev/null 2>&1 || return 0
  lsof -nP -iTCP:"$1" -sTCP:LISTEN 2>/dev/null |
    awk 'NR > 1 { print $1 " (pid " $2 ", user " $3 ")" }' | sort -u
}

# Exit 0 when something accepts connections on the port.
port_open() {
  if [ -n "$(port_listeners "$1")" ]; then return 0; fi
  if command -v nc >/dev/null 2>&1; then
    nc -z 127.0.0.1 "$1" >/dev/null 2>&1
    return
  fi
  (exec 3<>"/dev/tcp/127.0.0.1/$1") >/dev/null 2>&1
}

# The command line of a process, or nothing.
cmdline_of() { ps -ww -p "$1" -o command= 2>/dev/null || true; }

# Pid of the mongod this script started on DATA_DIR, or nothing. The pid file alone is not trusted:
# the process must be alive and be a mongod serving this exact --dbpath.
own_pid() {
  local pid cmd
  [ -f "$PID_FILE" ] || return 0
  pid="$(tr -dc '0-9' <"$PID_FILE" 2>/dev/null || true)"
  [ -n "$pid" ] || return 0
  kill -0 "$pid" 2>/dev/null || return 0
  cmd="$(cmdline_of "$pid")"
  case "$cmd" in
    *mongod*"--dbpath $DATA_DIR "* | *mongod*"--dbpath $DATA_DIR") printf '%s' "$pid" ;;
  esac
}

# The --port the given mongod was started with.
port_of() { cmdline_of "$1" | sed -n 's/.*--port \([0-9][0-9]*\).*/\1/p'; }

# ---------------------------------------------------------------------------------------------
# Talking to it: mongosh when present, otherwise a tiny PyMongo script

run_py() {
  local venv_py="$ROOT/apps/api/.venv/bin/python"
  if [ -x "$venv_py" ] && "$venv_py" -c 'import pymongo' >/dev/null 2>&1; then
    "$venv_py" "$@"
  elif command -v uv >/dev/null 2>&1; then
    uv run --quiet --no-project --with pymongo python "$@"
  else
    die "need mongosh (brew install mongosh) or uv with PyMongo (cd apps/api && uv sync)"
  fi
}

# run_db <mongosh javascript> <python>: run whichever the machine can run.
run_db() {
  if [ -n "$MONGOSH" ]; then
    "$MONGOSH" --quiet "$(direct_uri)" --eval "$1"
  else
    printf '%s\n' "$2" | run_py -
  fi
}

# Initiate the replica set if it has not been, then wait for PRIMARY. Prints RESULT:<what happened>.
JS_ENSURE='
const setName = process.env.DM_SET;
const host = "127.0.0.1:" + process.env.DM_PORT;
const deadline = Date.now() + Number(process.env.DM_WAIT) * 1000;
let h = db.hello();
if (!h.setName) {
  if (!h.isreplicaset) { print("RESULT:NOT_REPLSET"); quit(10); }
  try {
    rs.initiate({ _id: setName, members: [{ _id: 0, host: host }] });
    print("RESULT:INITIATED");
  } catch (e) {
    if (e.codeName !== "AlreadyInitialized") { print("RESULT:INITIATE_FAILED " + e.codeName); quit(12); }
  }
} else if (h.setName !== setName) {
  print("RESULT:OTHER_SET " + h.setName);
  quit(11);
}
while (Date.now() < deadline) {
  h = db.hello();
  if (h.isWritablePrimary) { print("RESULT:PRIMARY"); quit(0); }
  sleep(500);
}
print("RESULT:TIMEOUT");
quit(13);
'

PY_ENSURE='
import os, sys, time
from pymongo import MongoClient
from pymongo.errors import OperationFailure

port, name, wait = int(os.environ["DM_PORT"]), os.environ["DM_SET"], int(os.environ["DM_WAIT"])
client = MongoClient(f"mongodb://127.0.0.1:{port}/?directConnection=true", serverSelectionTimeoutMS=10000)
h = client.admin.command("hello")
if "setName" not in h:
    if not h.get("isreplicaset"):
        print("RESULT:NOT_REPLSET")
        sys.exit(10)
    try:
        client.admin.command("replSetInitiate", {"_id": name, "members": [{"_id": 0, "host": f"127.0.0.1:{port}"}]})
        print("RESULT:INITIATED")
    except OperationFailure as exc:
        if exc.code != 23:
            print(f"RESULT:INITIATE_FAILED {exc.codeName}")
            sys.exit(12)
elif h["setName"] != name:
    print("RESULT:OTHER_SET " + h["setName"])
    sys.exit(11)
deadline = time.time() + wait
while time.time() < deadline:
    if client.admin.command("hello").get("isWritablePrimary"):
        print("RESULT:PRIMARY")
        sys.exit(0)
    time.sleep(0.5)
print("RESULT:TIMEOUT")
sys.exit(13)
'

# What state is it in? Prints STATE:<PRIMARY|NOT_PRIMARY|NOT_INITIATED|NOT_IN_CONFIG> and, when the
# set exists but this node is not in it, CONFIG_HOSTS:<hosts the set's config names>.
JS_STATE='
const h = db.hello();
let state = h.isWritablePrimary ? "PRIMARY" : (h.setName ? "NOT_PRIMARY" : "NOT_INITIATED");
let hosts = "";
if (!h.setName && h.isreplicaset) {
  try {
    hosts = db.adminCommand({ replSetGetConfig: 1 }).config.members.map((m) => m.host).join(",");
    state = "NOT_IN_CONFIG";
  } catch (e) {}
}
print("STATE:" + state);
if (hosts) print("CONFIG_HOSTS:" + hosts);
'

PY_STATE='
import os
from pymongo import MongoClient

port = os.environ["DM_PORT"]
client = MongoClient("mongodb://127.0.0.1:" + port + "/?directConnection=true", serverSelectionTimeoutMS=5000)
h = client.admin.command("hello")
state = "PRIMARY" if h.get("isWritablePrimary") else ("NOT_PRIMARY" if h.get("setName") else "NOT_INITIATED")
hosts = ""
if "setName" not in h and h.get("isreplicaset"):
    try:
        hosts = ",".join(m["host"] for m in client.admin.command("replSetGetConfig")["config"]["members"])
        state = "NOT_IN_CONFIG"
    except Exception:
        pass
print("STATE:" + state)
if hosts:
    print("CONFIG_HOSTS:" + hosts)
'

# Pull one "KEY:value" line out of run_db output.
field() { printf '%s\n' "$2" | sed -n "s/^$1://p" | tail -n 1; }

ensure_primary() {
  local out rc=0 diag hosts
  out="$(run_db "$JS_ENSURE" "$PY_ENSURE" 2>&1)" || rc=$?
  case "$rc" in
    0) return 0 ;;
    10) err "the mongod on port $PORT is not running with --replSet, so it cannot be a replica set." ;;
    11) err "this data directory was initiated as another replica set: $(field 'RESULT' "$out" | sed 's/^OTHER_SET //')" ;;
    12) err "rs.initiate failed ($(field 'RESULT' "$out" | sed 's/^INITIATE_FAILED //')). See $LOG_FILE." ;;
    13)
      err "mongod did not become PRIMARY within ${WAIT_SECS}s. See $LOG_FILE."
      diag="$(run_db "$JS_STATE" "$PY_STATE" 2>/dev/null || true)"
      hosts="$(field 'CONFIG_HOSTS' "$diag")"
      if [ -n "$hosts" ]; then
        err "This data directory's replica set names $hosts, but mongod is listening on 127.0.0.1:$PORT,"
        err "so the node is not a member of its own set. Start it on the port it was created with,"
        err "or throw the data away: PORT=$PORT DATA_DIR=$DATA_DIR scripts/dev-mongo.sh reset --yes"
      fi
      ;;
    *)
      err "could not talk to mongod on 127.0.0.1:$PORT (exit $rc). Last output:"
      printf '%s\n' "$out" | tail -n 8 >&2
      ;;
  esac
  return 1
}

# ---------------------------------------------------------------------------------------------
# Commands

cmd_start() {
  local pid running_port holders MONGOD
  resolve_mongod
  pid="$(own_pid)"
  if [ -n "$pid" ]; then
    running_port="$(port_of "$pid")"
    if [ -n "$running_port" ] && [ "$running_port" != "$PORT" ]; then
      die "this data directory is already served by pid $pid on port $running_port. Use PORT=$running_port, or stop it first: scripts/dev-mongo.sh stop"
    fi
    say "mongod is already running (pid $pid) on 127.0.0.1:$PORT"
  else
    rm -f "$PID_FILE"
    if port_open "$PORT"; then
      holders="$(port_listeners "$PORT")"
      err "port $PORT is already in use, and not by a mongod this script started:"
      if [ -n "$holders" ]; then
        printf '%s\n' "$holders" | sed 's/^/dev-mongo:   /' >&2
      else
        err "  something accepts connections there (install lsof to see what)"
      fi
      err "Leave it alone and use it, or pick another port: PORT=27018 scripts/dev-mongo.sh start"
      exit 1
    fi
    mkdir -p "$DATA_DIR"
    say "starting mongod $("$MONGOD" --version 2>/dev/null | sed -n 's/^db version v//p') on 127.0.0.1:$PORT, data in $DATA_DIR"
    "$MONGOD" --replSet "$SET_NAME" --port "$PORT" --bind_ip 127.0.0.1 \
      --dbpath "$DATA_DIR" --logpath "$LOG_FILE" --logappend --pidfilepath "$PID_FILE" \
      --nounixsocket --wiredTigerCacheSizeGB "$WT_CACHE_GB" --fork >/dev/null || {
      err "mongod failed to start. Last lines of $LOG_FILE:"
      tail -n 15 "$LOG_FILE" >&2 2>/dev/null || true
      exit 1
    }
  fi
  ensure_primary || exit 1
  say "ready: MONGODB_URI=$(uri)"
}

cmd_stop() {
  local pid i=0
  pid="$(own_pid)"
  if [ -z "$pid" ]; then
    rm -f "$PID_FILE"
    say "not running: nothing to stop"
    return 0
  fi
  say "stopping mongod (pid $pid)"
  kill -TERM "$pid"
  while kill -0 "$pid" 2>/dev/null; do
    i=$((i + 1))
    if [ "$i" -gt 60 ]; then
      die "pid $pid is still shutting down after 30s. Look at $LOG_FILE; kill -9 $pid only as a last resort."
    fi
    sleep 0.5
  done
  rm -f "$PID_FILE"
  say "stopped"
}

cmd_status() {
  local pid holders state out p hosts=""
  pid="$(own_pid)"
  if [ -z "$pid" ]; then
    if port_open "$PORT"; then
      holders="$(port_listeners "$PORT")"
      say "not running (this script's mongod). Port $PORT is held by: ${holders:-something else}"
      exit 2
    fi
    say "stopped (data dir $DATA_DIR)"
    exit 1
  fi
  p="$(port_of "$pid")"
  [ -z "$p" ] || { PORT="$p"; DM_PORT="$p"; export DM_PORT; }
  state="UNREACHABLE"
  if out="$(run_db "$JS_STATE" "$PY_STATE" 2>/dev/null)"; then
    state="$(field 'STATE' "$out")"
    hosts="$(field 'CONFIG_HOSTS' "$out")"
  fi
  say "running pid=$pid port=$PORT state=${state:-UNKNOWN} data=$DATA_DIR log=$LOG_FILE"
  if [ "${state:-}" = "NOT_IN_CONFIG" ]; then
    say "the replica set config names $hosts, not 127.0.0.1:$PORT: start it on that port, or reset"
  fi
  [ "$state" = "PRIMARY" ] || exit 3
}

cmd_reset() {
  local pid lock_pid
  if [ "${1:-}" != "--yes" ]; then
    say "This stops mongod and deletes the dev database in $DATA_DIR (and $LOG_FILE, $PID_FILE)."
    say "Run again to confirm: scripts/dev-mongo.sh reset --yes"
    exit 2
  fi
  case "$DATA_DIR" in
    / | "$HOME" | "$ROOT" | "$ROOT/.data" | "$ROOT/apps/api/.data") die "refusing to delete $DATA_DIR" ;;
  esac
  if [ -e "$DATA_DIR" ] && [ ! -d "$DATA_DIR" ]; then die "$DATA_DIR is not a directory"; fi
  if [ -d "$DATA_DIR" ] && [ -n "$(ls -A "$DATA_DIR" 2>/dev/null)" ]; then
    if [ ! -e "$DATA_DIR/WiredTiger" ] && [ ! -e "$DATA_DIR/storage.bson" ]; then
      die "$DATA_DIR does not look like a MongoDB data directory (no WiredTiger or storage.bson); not deleting it"
    fi
  fi
  pid="$(own_pid)"
  [ -z "$pid" ] || cmd_stop
  if [ -s "$DATA_DIR/mongod.lock" ]; then
    lock_pid="$(tr -dc '0-9' <"$DATA_DIR/mongod.lock" 2>/dev/null || true)"
    if [ -n "$lock_pid" ] && kill -0 "$lock_pid" 2>/dev/null; then
      die "pid $lock_pid still has $DATA_DIR open and was not started by this script; stop it first"
    fi
  fi
  if [ -d "$DATA_DIR" ]; then
    rm -rf -- "$DATA_DIR"
    say "deleted $DATA_DIR"
  else
    say "nothing to delete: $DATA_DIR does not exist"
  fi
  rm -f -- "$LOG_FILE" "$PID_FILE"
}

cmd_shell() {
  if [ -n "$MONGOSH" ]; then
    exec "$MONGOSH" "$(uri)"
  fi
  say "mongosh not found; opening a PyMongo prompt with \`client\` connected (brew install mongosh for the real shell)"
  DM_URI="$(uri)" run_py -i -c 'import os; from pymongo import MongoClient; client = MongoClient(os.environ["DM_URI"]); client.admin.command("ping"); print("connected")'
}

main() {
  local sub="${1:-}"
  [ "$#" -eq 0 ] || shift
  case "$sub" in
    start) cmd_start ;;
    stop) cmd_stop ;;
    status) cmd_status ;;
    reset) cmd_reset "$@" ;;
    shell) cmd_shell ;;
    uri) uri; printf '\n' ;;
    -h | --help | help) usage ;;
    *) usage >&2; exit 2 ;;
  esac
}

main "$@"
