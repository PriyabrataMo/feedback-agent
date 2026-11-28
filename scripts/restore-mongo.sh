#!/usr/bin/env bash
# Restore one database from an archive written by scripts/backup-mongo.sh, with mongorestore.
#
#   CONFIRM_DB=<target db> scripts/restore-mongo.sh ARCHIVE --yes [--into DB] [--drop] [--db SRC] [--dry-run]
#   bun run restore:mongo -- ARCHIVE --dry-run          (bun passes what follows the script name on)
#
# This WRITES to a database, so it refuses to start without two confirmations:
#   --yes             on the command line, and
#   CONFIRM_DB=<name> in the environment, equal to the name of the database that will be written (the
#                     --into database when there is one). Typing the name is the point: a copied command
#                     line cannot point at the wrong database by accident.
# --dry-run needs neither and writes nothing.
#
# Restore drill (safe: a new database next to the live one, nothing is overwritten):
#   CONFIRM_DB=showbug_restore_check bun run restore:mongo -- backups/showbug-showbug_app-<stamp>.archive.gz \
#       --into showbug_restore_check --yes
# Disaster recovery (replaces the collections that are in the archive, in place):
#   CONFIRM_DB=showbug_app bun run restore:mongo -- backups/showbug-showbug_app-<stamp>.archive.gz --drop --yes
#
#   ARCHIVE         the file to restore, normally backups/showbug-<db>-<UTC time>.archive.gz
#   --into DB       write into DB instead of the database the archive came from (names match
#                   [A-Za-z0-9_-]{1,63}). The system databases admin, local and config are refused.
#   --drop          drop each collection that is in the archive from the target database before it is
#                   restored. Without it, a collection that already exists in the target and holds
#                   documents with the same _id makes the restore stop with an error. Collections that
#                   are NOT in the archive are left alone, so this replaces, it does not wipe.
#   --db NAME       the database the archive came from. Default: the <db> in the file name
#                   showbug-<db>-<stamp>.archive.gz. Needed only when the file was renamed.
#   --dry-run       check everything and ask mongorestore to read the archive (it connects, and writes
#                   nothing), then say what a real run would do
#   -h, --help      this text
#
# Environment:
#   MONGODB_URI       REQUIRED. Connection string of the cluster to restore INTO, with a user that may
#                     write to the target database: readWrite on it is enough (a restore creates
#                     collections and indexes, and drops collections with --drop). The users of the API
#                     are NOT enough on purpose: use an administrator for a restore. Read from the
#                     environment only and never put on a command line: it goes into a private temporary
#                     file (mode 600) that is handed to mongorestore with --config and deleted when this
#                     script exits. Everything mongorestore prints passes through a filter that hides the
#                     URI. Special characters in the password must be percent-encoded.
#   CONFIRM_DB        see above
#   MONGORESTORE_BIN  path to mongorestore. Default: mongorestore from PATH, then the Homebrew directories
#   TMPDIR            where the temporary files go
#
# Needs mongorestore 100.3.0 or newer (MongoDB Database Tools). It is not a dependency of this repo:
#   macOS:  brew tap mongodb/brew && brew trust mongodb/brew && brew install mongodb-database-tools
#   other:  https://www.mongodb.com/try/download/database-tools
#
# Exit codes: 0 restored, 1 the restore failed or mongorestore is missing, 2 bad usage, bad input or no
# confirmation. On Ctrl-C, kill or hangup it stops mongorestore, deletes its temporary files and exits
# 130 (INT), 143 (TERM) or 129 (HUP).
#
# Why there are two mongorestore runs: mongorestore exits 0 when nothing in the archive matches the
# database it was asked for ("0 documents restored"), and when every document of a collection that already
# exists is rejected as a duplicate. So the first run is mongorestore --dryRun -v, which reads the whole
# archive without writing anything and tells which collections it holds. The second run does the work
# with --stopOnError, and the script reads mongorestore's own summary line and fails unless it says that no
# document failed to restore.
#
# A restore that fails or is interrupted half way leaves the target database partly restored. Run it again
# with --drop (in place) or into a fresh database with --into.
#
# scripts/backup-mongo.sh is the counterpart. It carries its own copy of the small helper functions below,
# so that each script stays a single file.

set -u
set -o pipefail
LC_ALL=C
export LC_ALL
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MIN_TOOL_VERSION="100.3.0"

err() { printf 'restore-mongo: %s\n' "$*" >&2; }
say() { printf '%s\n' "$*"; }
die() {
  err "$*"
  exit 1
}
bad() {
  err "$*"
  err "run with --help for usage"
  exit 2
}

usage() {
  cat <<'EOF'
usage: CONFIRM_DB=<target db> scripts/restore-mongo.sh ARCHIVE --yes [--into DB] [--drop] [--db SRC]
       scripts/restore-mongo.sh ARCHIVE --dry-run

  ARCHIVE       file written by scripts/backup-mongo.sh (backups/showbug-<db>-<time>.archive.gz)
  --yes         required for a real run, together with CONFIRM_DB (below)
  --into DB     restore into DB instead of the database the archive came from
  --drop        drop each collection that is in the archive before restoring it (replaces it)
  --db SRC      the database the archive came from (default: from the file name)
  --dry-run     check the archive and the connection, write nothing

environment:
  MONGODB_URI       required; the cluster to restore INTO. Never put on a command line.
  CONFIRM_DB        required for a real run: the name of the database that will be written
  MONGORESTORE_BIN  path to mongorestore (default: from PATH)

see the header of this file for the rest
EOF
}

# ---------------------------------------------------------------------------------------------
# Small helpers (backup-mongo.sh has its own copy)

rel() {
  case "$1" in
    "$ROOT"/*) printf '%s' "${1#"$ROOT"/}" ;;
    *) printf '%s' "$1" ;;
  esac
}

# A database name this tooling will accept: 1-63 characters of [A-Za-z0-9_-], not starting with -
valid_db() {
  case "$1" in
    '' | -* | *[!A-Za-z0-9_-]*) return 1 ;;
  esac
  [ "${#1}" -le 63 ]
}

first_version() {
  printf '%s\n' "$1" | sed -n 's/[^0-9]*\([0-9][0-9]*\(\.[0-9][0-9]*\)*\).*/\1/p' | sed -n '1p'
}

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

human_size() {
  awk -v b="$1" 'BEGIN {
    if (b >= 1048576) printf "%.1f MiB", b / 1048576
    else if (b >= 1024) printf "%.1f KiB", b / 1024
    else printf "%d bytes", b
  }'
}

# Prints the reason and returns 0 when the URI cannot be used. It never prints the URI itself.
uri_problem() {
  local u="$1" rest auth
  case "$u" in
    mongodb://* | mongodb+srv://*) ;;
    *)
      printf '%s\n' 'it must start with mongodb:// or mongodb+srv://'
      return 0
      ;;
  esac
  case "$u" in
    *[[:space:]]* | *[[:cntrl:]]*)
      printf '%s\n' 'it contains a space or a control character'
      return 0
      ;;
    *'"'* | *\\*)
      printf '%s\n' 'it contains a double quote or a backslash: percent-encode it (%22, %5C)'
      return 0
      ;;
    *'<'* | *'>'*)
      printf '%s\n' 'it contains < or >: replace the <password> placeholder with the real password'
      return 0
      ;;
  esac
  rest="${u#*://}"
  auth="${rest%%[/?]*}"
  case "$auth" in
    *@*@*)
      printf '%s\n' 'the user name or password contains an unescaped @: percent-encode it (%40)'
      return 0
      ;;
    *@*) ;;
    *)
      case "$rest" in
        *@*)
          printf '%s\n' 'it has an @ that is not in the user info: percent-encode / ? # : @ in the password (%2F %3F %23 %3A %40)'
          return 0
          ;;
      esac
      ;;
  esac
  if [ -z "${auth##*@}" ]; then
    printf '%s\n' 'it names no host'
    return 0
  fi
  return 1
}

# ---------------------------------------------------------------------------------------------
# Arguments

ARCHIVE=""
SRC=""
SRC_FROM="the file name"
INTO=""
YES=0
DROP=0
DRY=0

while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help)
      usage
      exit 0
      ;;
    --yes)
      YES=1
      shift
      ;;
    --drop)
      DROP=1
      shift
      ;;
    --dry-run)
      DRY=1
      shift
      ;;
    --db)
      [ $# -ge 2 ] && [ -n "$2" ] && [ "${2#-}" = "$2" ] || bad "--db needs a database name"
      SRC="$2"
      SRC_FROM="--db"
      shift 2
      ;;
    --db=*)
      SRC="${1#--db=}"
      [ -n "$SRC" ] || bad "--db needs a database name"
      SRC_FROM="--db"
      shift
      ;;
    --into)
      [ $# -ge 2 ] && [ -n "$2" ] && [ "${2#-}" = "$2" ] || bad "--into needs a database name"
      INTO="$2"
      shift 2
      ;;
    --into=*)
      INTO="${1#--into=}"
      [ -n "$INTO" ] || bad "--into needs a database name"
      shift
      ;;
    -*) bad "unknown argument: $1" ;;
    *)
      [ -z "$ARCHIVE" ] || bad "only one archive file at a time (got '$ARCHIVE' and '$1')"
      ARCHIVE="$1"
      shift
      ;;
  esac
done

[ -n "$ARCHIVE" ] || bad "which archive? Pass the file, for example backups/showbug-showbug_app-20261025T220000Z.archive.gz"
if [ -L "$ARCHIVE" ] && [ ! -e "$ARCHIVE" ]; then bad "$ARCHIVE is a dangling symlink"; fi
[ -e "$ARCHIVE" ] || bad "no such file: $ARCHIVE"
[ -f "$ARCHIVE" ] || bad "not a regular file: $ARCHIVE"
[ -r "$ARCHIVE" ] || bad "cannot read $ARCHIVE"
[ -s "$ARCHIVE" ] || bad "$ARCHIVE is empty"
# gzip reads from stdin here on purpose: with a file name, some versions refuse names without a .gz suffix.
if ! gzip -t <"$ARCHIVE" 2>/dev/null; then
  bad "$(rel "$ARCHIVE") is not a complete gzip file (a backup made by scripts/backup-mongo.sh is one): it may be truncated or damaged"
fi

# The database the archive came from: --db, else the <db> of showbug-<db>-<stamp>.archive.gz
if [ -z "$SRC" ]; then
  base="${ARCHIVE##*/}"
  case "$base" in
    showbug-?*-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.archive.gz)
      SRC="${base#showbug-}"
      SRC="${SRC%-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.archive.gz}"
      ;;
    *)
      bad "cannot tell which database '$base' holds, because the name is not showbug-<db>-<time>.archive.gz. Pass --db NAME (the database the archive was made from)."
      ;;
  esac
fi
valid_db "$SRC" || bad "invalid database name '$SRC' (from $SRC_FROM): use 1-63 characters of A-Z a-z 0-9 _ - and do not start with -"
TGT="${INTO:-$SRC}"
valid_db "$TGT" || bad "invalid database name '$TGT' for --into: use 1-63 characters of A-Z a-z 0-9 _ - and do not start with -"
case "$TGT" in
  admin | local | config) bad "refusing to restore into the system database '$TGT'" ;;
esac

# The two confirmations. A dry run needs neither.
if [ "$DRY" != 1 ]; then
  if [ "$YES" != 1 ] || [ -z "${CONFIRM_DB:-}" ]; then
    FLAGS=" --yes"
    if [ -n "$INTO" ]; then FLAGS="$FLAGS --into $INTO"; fi
    if [ "$DROP" = 1 ]; then FLAGS="$FLAGS --drop"; fi
    err "refusing to write into database '$TGT' without confirmation."
    err "  A restore changes data. Add --yes and set CONFIRM_DB to the name of the database that will be written:"
    err "    CONFIRM_DB=$TGT bun run restore:mongo -- $(rel "$ARCHIVE")$FLAGS"
    err "  (use --dry-run to look first)"
    exit 2
  fi
  if [ "${CONFIRM_DB}" != "$TGT" ]; then
    err "refusing: CONFIRM_DB is '${CONFIRM_DB}' but the database that would be written is '$TGT'."
    err "  Set CONFIRM_DB=$TGT if that is really the database you mean."
    exit 2
  fi
fi

# The URI: taken from the environment into a shell variable, then removed from the environment so that
# nothing started from here inherits it. It is never printed and never on a command line.
URI="${MONGODB_URI:-}"
unset MONGODB_URI
if [ -z "$URI" ]; then
  err "MONGODB_URI is not set."
  err "  local replica set:  MONGODB_URI='mongodb://127.0.0.1:27017/?replicaSet=rs0' CONFIRM_DB=$TGT bun run restore:mongo -- $(rel "$ARCHIVE") --yes"
  err "  Atlas: the connection string of a user that may write to '$TGT' (docs/deploy.md, \"Backups and a restore drill\")"
  exit 2
fi
why="$(uri_problem "$URI")" && bad "MONGODB_URI cannot be used: $why"

# What must never reach the terminal: the whole URI, its user info, and the password inside it. After
# the checks above there is a user info only when the part before the first / or ? has exactly one @.
NL=$'\n'
URI_REST="${URI#*://}"
URI_AUTH="${URI_REST%%[/?]*}"
URI_HOST="${URI_AUTH##*@}"
SECRETS="$URI"
case "$URI_AUTH" in
  *@*)
    URI_USER="${URI_AUTH%@*}"
    SECRETS="$SECRETS$NL$URI_USER"
    case "$URI_USER" in
      *:*) SECRETS="$SECRETS$NL${URI_USER#*:}" ;;
    esac
    ;;
esac

# Everything the tool prints goes through this: literal replacement (index/substr, so no character in a
# password can act as a pattern) of each secret above, then a catch-all for any other URI with credentials
# in it. The secrets reach awk through the environment, never through argv. The path of the archive is
# shortened to <archive> as well, because mongorestore repeats it on many lines.
redact() {
  RD_SECRETS="$SECRETS" RD_PATH="$ARCHIVE" awk '
    BEGIN {
      n = split(ENVIRON["RD_SECRETS"], secret, "\n")
      path = ENVIRON["RD_PATH"]
    }
    {
      line = $0
      for (k = 1; k <= n; k++) {
        s = secret[k]
        if (s == "") continue
        out = ""
        while ((i = index(line, s)) > 0) {
          out = out substr(line, 1, i - 1) "***"
          line = substr(line, i + length(s))
        }
        line = out line
      }
      if (path != "") {
        out = ""
        while ((i = index(line, path)) > 0) {
          out = out substr(line, 1, i - 1) "<archive>"
          line = substr(line, i + length(path))
        }
        line = out line
      }
      print line
      fflush()
    }
  ' | sed -E 's#(mongodb(\+srv)?://)[^/@[:space:]]*@#\1***@#g'
}

# What of mongorestore's log is worth showing: these four kinds of lines are internal chatter. Filtered
# first, then redacted, then cut: cutting before redacting could leave half of a secret on screen.
show_log() {
  grep -v -E 'reading metadata for |index: &idx\.IndexDocument|using write concern|preparing collections to restore from' "$1" |
    redact | cut -c1-300 | sed 's/^/  /'
}

# ---------------------------------------------------------------------------------------------
# The tool

TOOL=""
if [ -n "${MONGORESTORE_BIN:-}" ]; then
  TOOL="$MONGORESTORE_BIN"
  [ -f "$TOOL" ] && [ -x "$TOOL" ] || die "MONGORESTORE_BIN is not an executable file: $TOOL"
else
  TOOL="$(command -v mongorestore || true)"
  if [ -z "$TOOL" ]; then
    for c in /opt/homebrew/bin/mongorestore /usr/local/bin/mongorestore; do
      if [ -x "$c" ]; then
        TOOL="$c"
        break
      fi
    done
  fi
fi

BYTES="$(wc -c <"$ARCHIVE" | tr -d '[:space:]')"
say "archive    $(rel "$ARCHIVE")   ($(human_size "${BYTES:-0}"))"
if [ "$TGT" = "$SRC" ]; then
  say "database   $SRC   (from $SRC_FROM), restored in place"
else
  say "database   $SRC   (from $SRC_FROM)  ->  $TGT   (--into)"
fi
say "cluster    $URI_HOST   (credentials hidden)"
if [ "$DROP" = 1 ]; then
  say "mode       --drop: each collection that is in the archive is dropped from '$TGT' first, then restored"
else
  say "mode       no --drop: a collection that already holds the same documents in '$TGT' makes the restore fail"
fi

if [ -z "$TOOL" ]; then
  err "mongorestore is not installed. It is part of the MongoDB Database Tools."
  err "  macOS:  brew tap mongodb/brew && brew trust mongodb/brew && brew install mongodb-database-tools"
  err "          (on a Homebrew that has no 'brew trust', leave that step out)"
  err "  other:  https://www.mongodb.com/try/download/database-tools"
  err "  installed somewhere else? set MONGORESTORE_BIN=/path/to/mongorestore"
  exit 1
fi
TOOL_VERSION_LINE="$("$TOOL" --version 2>/dev/null | sed -n '1p')"
TOOL_VERSION="$(first_version "$TOOL_VERSION_LINE")"
if [ -z "$TOOL_VERSION" ]; then
  err "warning: could not read the version of $TOOL; assuming it understands --config (mongorestore $MIN_TOOL_VERSION or newer)"
elif ! version_ge "$TOOL_VERSION" "$MIN_TOOL_VERSION"; then
  die "mongorestore $TOOL_VERSION is too old: this script needs $MIN_TOOL_VERSION or newer (it passes the URI with --config). Upgrade the MongoDB Database Tools."
fi
say "tool       $TOOL   (${TOOL_VERSION:-version unknown})"

# ---------------------------------------------------------------------------------------------
# Run it

CFG=""
LOG=""
TOOL_PID=""
RESTORING=0
# shellcheck disable=SC2329
# (shellcheck 0.11 calls the EXIT trap's function "never invoked" once the script ends in `exit`.)
cleanup() {
  if [ -n "$TOOL_PID" ]; then kill "$TOOL_PID" 2>/dev/null; fi
  if [ -n "$CFG" ]; then rm -f "$CFG"; fi
  if [ -n "$LOG" ]; then rm -f "$LOG"; fi
}
# shellcheck disable=SC2329
on_signal() {
  if [ "$RESTORING" = 1 ]; then
    err "interrupted while restoring: database '$TGT' may now be partly restored. Run it again with --drop, or restore into a fresh database with --into."
  fi
  exit "$1"
}
trap cleanup EXIT
trap 'on_signal 129' HUP
trap 'on_signal 130' INT
trap 'on_signal 143' TERM

CFG="$(mktemp "${TMPDIR:-/tmp}/showbug-restore-cfg.XXXXXX")" || die "cannot create a temporary file in ${TMPDIR:-/tmp}"
LOG="$(mktemp "${TMPDIR:-/tmp}/showbug-restore-log.XXXXXX")" || die "cannot create a temporary file in ${TMPDIR:-/tmp}"
chmod 600 "$CFG" "$LOG"
# printf is a shell builtin: the URI is written to the file without appearing in any process's arguments.
printf 'uri: "%s"\n' "$URI" >"$CFG" || die "cannot write the temporary config file"

# Only the part of the archive that belongs to SRC, and renamed when it goes to another database.
NSARGS=(--nsInclude="$SRC.*")
if [ "$TGT" != "$SRC" ]; then NSARGS+=(--nsFrom="$SRC.*" --nsTo="$TGT.*"); fi

# run_tool: the tool's output goes to $LOG, its exit status to $RC. It runs in the background and is waited
# for, so that a signal reaches this script at once and cleanup can stop it.
RC=0
run_tool() {
  : >"$LOG"
  "$TOOL" --config="$CFG" "$@" >"$LOG" 2>&1 &
  TOOL_PID=$!
  wait "$TOOL_PID"
  RC=$?
  TOOL_PID=""
}

# Two lines of mongorestore's -v output are read: the collections it would restore (namespace before the
# rename, one per line) and the databases that the archive holds.
# shellcheck disable=SC2016
# (the backticks are literal: mongorestore wraps every namespace in them)
collections_found() { sed -n 's/.*found collection `\([^`]*\)` bson to restore to `[^`]*`.*/\1/p' "$LOG"; }
# shellcheck disable=SC2016
databases_in_archive() { sed -n 's/.*archive prelude `\([^`.]*\)\..*/\1/p' "$LOG"; }

# 1. Read the whole archive without writing anything.
say "checking   mongorestore --dryRun: connects, reads the whole archive, writes nothing ..."
run_tool --archive="$ARCHIVE" --gzip --dryRun -v ${NSARGS[@]+"${NSARGS[@]}"}
if [ "$RC" -ne 0 ]; then
  show_log "$LOG"
  die "mongorestore could not read the archive or connect (exit $RC), see above. Nothing was restored."
fi
FOUND="$(collections_found | sed "s/^$SRC\\.//" | sort | tr '\n' ' ' | sed 's/ $//')"
NFOUND="$(collections_found | grep -c .)"
if [ "$NFOUND" -eq 0 ]; then
  HAVE="$(databases_in_archive | sort -u | tr '\n' ' ' | sed 's/ $//')"
  if [ -n "$HAVE" ]; then
    die "the archive holds no collection of database '$SRC'. It holds: ${HAVE// /, }. Pass --db with the right name. Nothing was restored."
  fi
  die "the archive holds no collections at all. Nothing was restored."
fi
say "archive    holds $NFOUND collection(s) of $SRC: ${FOUND// /, }"

if [ "$DRY" = 1 ]; then
  if [ "$DROP" = 1 ]; then
    say "dry run: a real run would drop those collections from '$TGT' (where they exist) and restore them."
  else
    say "dry run: a real run would restore them into '$TGT'."
  fi
  say "dry run: a real run needs --yes and CONFIRM_DB=$TGT. Nothing was written."
  exit 0
fi

# 2. The restore.
say "restoring  into $TGT ... (mongorestore's log is shown when it has finished)"
RESTORING=1
if [ "$DROP" = 1 ]; then
  run_tool --archive="$ARCHIVE" --gzip --stopOnError --drop ${NSARGS[@]+"${NSARGS[@]}"}
else
  run_tool --archive="$ARCHIVE" --gzip --stopOnError ${NSARGS[@]+"${NSARGS[@]}"}
fi
RESTORING=0
show_log "$LOG"

# (mongorestore puts a TAB, not a space, between the time stamp and the message.)
SUMMARY="$(sed -n 's/.*[[:space:]]\([0-9][0-9]*\) document(s) restored successfully\. \([0-9][0-9]*\) document(s) failed to restore\..*/\1 \2/p' "$LOG" | sed -n '$p')"
DONE_DOCS="${SUMMARY%% *}"
FAILED_DOCS="${SUMMARY##* }"

if [ "$RC" -ne 0 ] || [ -z "$SUMMARY" ] || [ "$FAILED_DOCS" != 0 ]; then
  if grep -q 'E11000\|duplicate key' "$LOG"; then
    err "hint: documents with the same _id already exist in '$TGT'. Use --drop to replace the collections of the archive, or --into <a new database>."
  fi
  if grep -q -i 'not authorized\|unauthorized\|requires authentication' "$LOG"; then
    err "hint: the user in MONGODB_URI may not write to '$TGT'. A restore needs readWrite on the target database (and an administrator for a restore of showbug_app)."
  fi
  if [ -z "$SUMMARY" ] && [ "$RC" -eq 0 ]; then
    die "mongorestore exited 0 but printed no result line, so the outcome is unknown. Check '$TGT' before relying on it."
  fi
  die "the restore did not complete (mongorestore exit $RC${SUMMARY:+, $FAILED_DOCS document(s) failed}). '$TGT' may be partly restored: run it again with --drop, or restore into a fresh database with --into."
fi

say "ok         restored ${DONE_DOCS} document(s) of $NFOUND collection(s) into '$TGT' on $URI_HOST"
if [ "$TGT" != "$SRC" ]; then
  say "note       '$TGT' is a copy next to '$SRC'. When you have checked it, drop it (mongosh: db.getSiblingDB('$TGT').dropDatabase())."
fi
exit 0
