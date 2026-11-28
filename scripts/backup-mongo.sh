#!/usr/bin/env bash
# Back up ONE MongoDB database into a compressed archive file, with mongodump.
#
#   scripts/backup-mongo.sh --db NAME [--keep N] [--allow-empty] [--dry-run]
#   bun run backup:mongo -- --db NAME [--keep N]        (bun passes what follows the script name on)
#
# Writes <BACKUP_DIR>/showbug-<db>-<UTC time>.archive.gz, for example
#   backups/showbug-showbug_app-20261025T220000Z.archive.gz
# The archive is written under a .partial name and renamed only when mongodump has finished and the
# result looks sane, so an interrupted run never leaves something that looks like a backup.
#
# One database per run. The API keeps its data in showbug_app (production) or showbug_dev (local) and
# the waitlist in showbug, so back up both: run it once for each.
#
#   --db NAME       the database to dump. Default: $MONGODB_DB. There is no other default, on purpose:
#                   mongodump exits 0 for a database that does not exist, and a backup of nothing that
#                   looks like a backup is worse than an error. Names match [A-Za-z0-9_-]{1,63}.
#   --keep N        afterwards, keep only the newest N archives of THIS database in BACKUP_DIR (N >= 1)
#                   and delete the older ones. Only names of the exact form
#                   showbug-<db>-<8 digits>T<6 digits>Z.archive.gz are ever touched. Nothing is deleted
#                   when the backup failed.
#   --allow-empty   accept a dump that contains no collections (otherwise that is an error)
#   --dry-run       check the inputs and the tool and say what would happen; write nothing
#   -h, --help      this text
#
# Environment:
#   MONGODB_URI     REQUIRED. Connection string of the cluster to back up. Read from the environment
#                   only, and NEVER put on a command line (a command line is visible to every user of
#                   the machine through ps). It is written to a private temporary file (mode 600) that
#                   is handed to mongodump with --config, and the file is deleted when this script
#                   exits. Special characters in the password must be percent-encoded. Everything
#                   mongodump prints passes through a filter that hides the URI, because mongodump
#                   itself prints the full URI, password included, when a connection fails.
#   MONGODB_DB      the database, when --db is not given
#   BACKUP_DIR      where archives go. Default <repo>/backups (gitignored). A relative value is
#                   relative to the current directory. Created with mode 700: the archives hold
#                   customer data.
#   MONGODUMP_BIN   path to mongodump. Default: mongodump from PATH, then the Homebrew directories
#   TMPDIR          where the temporary files go
#
# Needs mongodump 100.3.0 or newer (MongoDB Database Tools). It is not a dependency of this repo:
#   macOS:  brew tap mongodb/brew && brew trust mongodb/brew && brew install mongodb-database-tools
#   other:  https://www.mongodb.com/try/download/database-tools
#
# Exit codes: 0 done, 1 the backup failed or mongodump is missing, 2 bad usage or a bad input.
#
# Not a snapshot: collections are read one after another while the API keeps writing. For the pilot
# that is fine. Atlas M10 and up has continuous cloud backups with real point-in-time restore: use
# those as well once the cluster is not the free tier (docs/deploy.md).
#
# scripts/restore-mongo.sh is the counterpart. It carries its own copy of the small helper functions
# below, so that each script stays a single file.

set -u
set -o pipefail
LC_ALL=C
export LC_ALL
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MIN_TOOL_VERSION="100.3.0"

err() { printf 'backup-mongo: %s\n' "$*" >&2; }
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
usage: scripts/backup-mongo.sh --db NAME [--keep N] [--allow-empty] [--dry-run]

  --db NAME       database to dump (default: $MONGODB_DB). The API: showbug_app (production),
                  showbug_dev (local). The waitlist: showbug.
  --keep N        afterwards keep only the newest N archives of this database in BACKUP_DIR
  --allow-empty   accept a dump with no collections in it
  --dry-run       check everything, write nothing

environment:
  MONGODB_URI     required; the cluster to back up. Never put on a command line.
  BACKUP_DIR      default <repo>/backups (created with mode 700)
  MONGODUMP_BIN   path to mongodump (default: from PATH)

writes <BACKUP_DIR>/showbug-<db>-<UTC time>.archive.gz     see the header of this file for the rest
EOF
}

# ---------------------------------------------------------------------------------------------
# Small helpers (restore-mongo.sh has its own copy)

file_mode() { stat -L -c '%a' "$1" 2>/dev/null || stat -L -f '%Lp' "$1" 2>/dev/null; }

rel() {
  case "$1" in
    "$ROOT"/*) printf '%s' "${1#"$ROOT"/}" ;;
    *) printf '%s' "$1" ;;
  esac
}

# A database name this tooling will accept: 1-63 characters of [A-Za-z0-9_-], not starting with -
# (so that "--db --keep" is caught instead of becoming a database called --keep).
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

DB="${MONGODB_DB:-}"
KEEP=""
KEEP_GIVEN=0
DRY=0
ALLOW_EMPTY=0

while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help)
      usage
      exit 0
      ;;
    --db)
      [ $# -ge 2 ] && [ "${2#-}" = "$2" ] || bad "--db needs a database name"
      DB="$2"
      shift 2
      ;;
    --db=*)
      DB="${1#--db=}"
      shift
      ;;
    --keep)
      [ $# -ge 2 ] && [ "${2#-}" = "$2" ] || bad "--keep needs a number"
      KEEP="$2"
      KEEP_GIVEN=1
      shift 2
      ;;
    --keep=*)
      KEEP="${1#--keep=}"
      KEEP_GIVEN=1
      shift
      ;;
    --allow-empty)
      ALLOW_EMPTY=1
      shift
      ;;
    --dry-run)
      DRY=1
      shift
      ;;
    *) bad "unknown argument: $1" ;;
  esac
done

if [ -z "$DB" ]; then
  bad "which database? Pass --db NAME (the API: showbug_app in production, showbug_dev locally; the waitlist: showbug)"
fi
valid_db "$DB" || bad "invalid database name '$DB': use 1-63 characters of A-Z a-z 0-9 _ - and do not start with -"

if [ "$KEEP_GIVEN" = 1 ]; then
  case "$KEEP" in
    '') bad "--keep needs a number" ;;
    *[!0-9]*) bad "--keep needs a whole number, got '$KEEP'" ;;
  esac
  if [ "${#KEEP}" -gt 6 ] || [ "$KEEP" -lt 1 ]; then
    bad "--keep needs a number from 1 to 999999, got '$KEEP'"
  fi
fi

# The URI: taken from the environment into a shell variable, then removed from the environment so that
# nothing started from here inherits it. It is never printed and never on a command line.
URI="${MONGODB_URI:-}"
unset MONGODB_URI
if [ -z "$URI" ]; then
  err "MONGODB_URI is not set."
  err "  local replica set:  MONGODB_URI='mongodb://127.0.0.1:27017/?replicaSet=rs0' bun run backup:mongo -- --db showbug_dev"
  err "  Atlas: the connection string of a user that may read the database (docs/deploy.md, \"Backups and a restore drill\")"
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

# Everything the tool prints goes through this: literal replacement (index/substr, so no character in
# a password can act as a pattern) of each secret above, then a catch-all for any other URI with
# credentials in it. The secrets reach awk through the environment, never through argv.
redact() {
  RD_SECRETS="$SECRETS" awk '
    BEGIN { n = split(ENVIRON["RD_SECRETS"], secret, "\n") }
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
      print line
      fflush()
    }
  ' | sed -E 's#(mongodb(\+srv)?://)[^/@[:space:]]*@#\1***@#g'
}

# ---------------------------------------------------------------------------------------------
# Where the archive goes

BACKUP_DIR="${BACKUP_DIR:-$ROOT/backups}"
while [ "${#BACKUP_DIR}" -gt 1 ] && [ "${BACKUP_DIR%/}" != "$BACKUP_DIR" ]; do BACKUP_DIR="${BACKUP_DIR%/}"; done
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FINAL="$BACKUP_DIR/showbug-$DB-$STAMP.archive.gz"
PARTIAL="$FINAL.partial"

if [ -e "$FINAL" ] || [ -e "$PARTIAL" ]; then
  die "$(rel "$FINAL") (or its .partial file) already exists: another backup of this database started in the same second. Wait a moment and run it again."
fi

say "database  $DB"
say "cluster   $URI_HOST   (credentials hidden)"
say "file      $(rel "$FINAL")"
if [ -n "$KEEP" ]; then say "keep      the newest $KEEP archive(s) of $DB"; fi

# ---------------------------------------------------------------------------------------------
# The tool

TOOL=""
if [ -n "${MONGODUMP_BIN:-}" ]; then
  TOOL="$MONGODUMP_BIN"
  [ -f "$TOOL" ] && [ -x "$TOOL" ] || die "MONGODUMP_BIN is not an executable file: $TOOL"
else
  TOOL="$(command -v mongodump || true)"
  if [ -z "$TOOL" ]; then
    for c in /opt/homebrew/bin/mongodump /usr/local/bin/mongodump; do
      if [ -x "$c" ]; then
        TOOL="$c"
        break
      fi
    done
  fi
fi
if [ -z "$TOOL" ]; then
  err "mongodump is not installed. It is part of the MongoDB Database Tools."
  err "  macOS:  brew tap mongodb/brew && brew trust mongodb/brew && brew install mongodb-database-tools"
  err "          (on a Homebrew that has no 'brew trust', leave that step out)"
  err "  other:  https://www.mongodb.com/try/download/database-tools"
  err "  installed somewhere else? set MONGODUMP_BIN=/path/to/mongodump"
  exit 1
fi
TOOL_VERSION_LINE="$("$TOOL" --version 2>/dev/null | sed -n '1p')"
TOOL_VERSION="$(first_version "$TOOL_VERSION_LINE")"
if [ -z "$TOOL_VERSION" ]; then
  err "warning: could not read the version of $TOOL; assuming it understands --config (mongodump $MIN_TOOL_VERSION or newer)"
elif ! version_ge "$TOOL_VERSION" "$MIN_TOOL_VERSION"; then
  die "mongodump $TOOL_VERSION is too old: this script needs $MIN_TOOL_VERSION or newer (it passes the URI with --config). Upgrade the MongoDB Database Tools."
fi
say "tool      $TOOL   (${TOOL_VERSION:-version unknown})"

# prune KEEP EXTRA DELETE: of the archives of this database, oldest first, drop all but the newest KEEP.
# EXTRA counts an archive that does not exist yet (1 for a dry run). DELETE=1 deletes, otherwise only
# says what would go. File names are fixed-width timestamps, so name order is time order.
prune() {
  local keep="$1" extra="$2" del="$3" f total=0 drop i=0
  for f in "$BACKUP_DIR"/showbug-"$DB"-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.archive.gz; do
    if [ -f "$f" ] && [ ! -L "$f" ]; then total=$((total + 1)); fi
  done
  drop=$((total + extra - keep))
  if [ "$drop" -le 0 ]; then
    say "pruning   nothing to remove ($total existing + $extra new, keeping $keep)"
    return 0
  fi
  for f in "$BACKUP_DIR"/showbug-"$DB"-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.archive.gz; do
    if [ -f "$f" ] && [ ! -L "$f" ]; then
      if [ "$i" -ge "$drop" ]; then break; fi
      i=$((i + 1))
      if [ "$del" = 1 ]; then
        if rm -f -- "$f"; then say "pruning   removed $(rel "$f")"; else err "could not remove $f"; fi
      else
        say "pruning   would remove $(rel "$f")"
      fi
    fi
  done
}

if [ "$DRY" = 1 ]; then
  say "dry run: would run   $(basename "$TOOL") --config=<private temp file holding the URI> --db=$DB --archive=$(rel "$PARTIAL") --gzip"
  if [ -n "$KEEP" ]; then prune "$KEEP" 1 0; fi
  say "dry run: nothing was written."
  exit 0
fi

# ---------------------------------------------------------------------------------------------
# Run it

CFG=""
LOG=""
TOOL_PID=""
# shellcheck disable=SC2329
# (shellcheck 0.11 calls the EXIT trap's function "never invoked" once the script ends in `exit`.)
cleanup() {
  if [ -n "$TOOL_PID" ]; then kill "$TOOL_PID" 2>/dev/null; fi
  if [ -n "$CFG" ]; then rm -f "$CFG"; fi
  if [ -n "$LOG" ]; then rm -f "$LOG"; fi
  if [ -n "$PARTIAL" ]; then rm -f "$PARTIAL"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [ ! -d "$BACKUP_DIR" ]; then
  mkdir -p "$BACKUP_DIR" || die "cannot create $BACKUP_DIR"
  chmod 700 "$BACKUP_DIR" 2>/dev/null
fi
[ -w "$BACKUP_DIR" ] || die "cannot write to $BACKUP_DIR"
mode="$(file_mode "$BACKUP_DIR")"
case "$mode" in
  700 | 500 | '') ;;
  *) err "warning: $BACKUP_DIR has mode $mode. Backups hold customer data: chmod 700 '$BACKUP_DIR'" ;;
esac

CFG="$(mktemp "${TMPDIR:-/tmp}/showbug-dump-cfg.XXXXXX")" || die "cannot create a temporary file in ${TMPDIR:-/tmp}"
LOG="$(mktemp "${TMPDIR:-/tmp}/showbug-dump-log.XXXXXX")" || die "cannot create a temporary file in ${TMPDIR:-/tmp}"
chmod 600 "$CFG" "$LOG"
# printf is a shell builtin: the URI is written to the file without appearing in any process's arguments.
printf 'uri: "%s"\n' "$URI" >"$CFG" || die "cannot write the temporary config file"

say "dumping   $DB ..."
"$TOOL" --config="$CFG" --db="$DB" --archive="$PARTIAL" --gzip >"$LOG" 2>&1 &
TOOL_PID=$!
wait "$TOOL_PID"
rc=$?
TOOL_PID=""

redact <"$LOG" | sed 's/^/  /'

if [ "$rc" -ne 0 ]; then
  note=""
  if [ -n "$KEEP" ]; then note=", and nothing was pruned"; fi
  die "mongodump failed (exit $rc), see above. No backup was kept$note."
fi
if [ ! -s "$PARTIAL" ]; then
  die "mongodump reported success but wrote no file. No backup was kept."
fi

COLLS="$(grep -c 'done dumping ' "$LOG" 2>/dev/null || true)"
DOCS="$(sed -n 's/.*done dumping .*(\([0-9][0-9]*\) documents\{0,1\}).*/\1/p' "$LOG" | awk '{ s += $1 } END { print s + 0 }')"
COLLS="${COLLS:-0}"
if [ "$COLLS" -eq 0 ] && [ "$ALLOW_EMPTY" != 1 ]; then
  die "the archive has no collections in it: database '$DB' does not exist on that cluster, is empty, or the user may not read it. No backup was kept. (Pass --allow-empty if an empty database is expected.)"
fi

if ! mv "$PARTIAL" "$FINAL"; then
  die "could not rename the finished archive to $(rel "$FINAL")"
fi
PARTIAL=""
BYTES="$(wc -c <"$FINAL" | tr -d '[:space:]')"
say "ok        $(rel "$FINAL")   ($(human_size "${BYTES:-0}"), $COLLS collections, $DOCS documents)"

if [ -n "$KEEP" ]; then prune "$KEEP" 0 1; fi
exit 0
