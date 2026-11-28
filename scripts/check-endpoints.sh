#!/usr/bin/env bash
# Uptime and certificate check for the six public URLs (the uptime workflow runs it; so can you). Needs curl and openssl.
#
#   scripts/check-endpoints.sh                     the six below
#   scripts/check-endpoints.sh 'URL|REGEX' ...     only these. REGEX (extended) is what the body must contain; leave it
#                                                  out to check the status alone. This is also how a test points it at a
#                                                  local server: scripts/check-endpoints.sh 'http://127.0.0.1:8123/readyz|"ok" *: *true'
#
# Each URL must answer 200 within CHECK_TIMEOUT (10) seconds, with the right body, and for https the certificate must
# have at least CERT_MIN_DAYS (14) days left. Caddy renews 30 days ahead, so under 14 means the renewal has been
# failing for more than two weeks. A failed check is tried CHECK_RETRIES (1) more times, 5 seconds apart, so one lost
# packet does not wake anyone. Every endpoint is public: no credential is used or needed.
#
# Exit 0 when everything passed, 1 with every failure listed at the end.

set -uo pipefail
export LC_ALL=C

TIMEOUT="${CHECK_TIMEOUT:-10}"
RETRIES="${CHECK_RETRIES:-1}"
CERT_MIN_DAYS="${CERT_MIN_DAYS:-14}"

DEFAULTS='https://dev-api.showbugai.com/readyz|"ok" *: *true
https://preprod-api.showbugai.com/readyz|"ok" *: *true
https://api.showbugai.com/readyz|"ok" *: *true
https://dev.showbugai.com/login|
https://preprod.showbugai.com/login|
https://app.showbugai.com/login|'

if [ $# -gt 0 ]; then TARGETS="$(printf '%s\n' "$@")"; else TARGETS="$DEFAULTS"; fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/showbug-check.XXXXXX")" || exit 2
trap 'rm -rf "$WORK"' EXIT
BODY="$WORK/body"
ERR="$WORK/err"

# A bound on a TLS handshake that never answers: openssl has no timeout of its own. Absent on macOS without coreutils.
BOUND=()
if command -v timeout >/dev/null 2>&1; then BOUND=(timeout 10); elif command -v gtimeout >/dev/null 2>&1; then BOUND=(gtimeout 10); fi

# probe URL REGEX: 0 when it answers 200 with the right body. Leaves CODE, SECS and WHY behind.
probe() {
  local url="$1" needle="$2" attempt=0 meta
  while :; do
    WHY=""
    meta="$(curl -sS -o "$BODY" -w '%{http_code} %{time_total}' --max-time "$TIMEOUT" "$url" 2>"$ERR")" || true
    CODE="${meta%% *}"
    SECS="${meta#* }"
    if [ "$CODE" = 200 ]; then
      if [ -z "$needle" ] || grep -Eq -- "$needle" "$BODY"; then return 0; fi
      WHY="the body does not match $needle"
    elif [ -z "$CODE" ] || [ "$CODE" = 000 ]; then
      CODE=000
      WHY="no answer: $(head -n 1 "$ERR" 2>/dev/null)"
    else
      WHY="status $CODE"
    fi
    if [ "$attempt" -ge "$RETRIES" ]; then return 1; fi
    attempt=$((attempt + 1))
    sleep 5
  done
}

# cert_days HOST PORT: whole days until the certificate that host presents expires (negative once it has).
cert_days() {
  local end epoch
  end="$("${BOUND[@]+"${BOUND[@]}"}" openssl s_client -connect "$1:$2" -servername "$1" </dev/null 2>/dev/null |
    openssl x509 -noout -enddate 2>/dev/null)" || return 1
  end="${end#notAfter=}"
  [ -n "$end" ] || return 1
  # GNU date first (the runner), then BSD date (a Mac).
  epoch="$(date -u -d "$end" +%s 2>/dev/null || date -u -j -f '%b %e %T %Y %Z' "$end" +%s 2>/dev/null)" || return 1
  echo $(((epoch - $(date -u +%s)) / 86400))
}

checked=0
failures=""
while IFS= read -r target; do
  [ -n "$target" ] || continue
  url="${target%%|*}"
  needle=""
  case "$target" in *'|'*) needle="${target#*|}" ;; esac
  checked=$((checked + 1))
  CODE=000 SECS=0 WHY=""
  if probe "$url" "$needle"; then ok=1; else ok=0; fi
  cert=""
  case "$url" in
    https://*)
      if [ "$CODE" != 000 ]; then # a dead host has no certificate to read, and the failure is already known
        hostport="${url#https://}"
        hostport="${hostport%%/*}"
        host="${hostport%%:*}"
        port=443
        case "$hostport" in *:*) port="${hostport##*:}" ;; esac
        days="$(cert_days "$host" "$port")" || { sleep 2; days="$(cert_days "$host" "$port")" || days=""; }
        if [ -z "$days" ]; then
          ok=0
          WHY="${WHY:+$WHY; }the certificate cannot be read"
        elif [ "$days" -lt "$CERT_MIN_DAYS" ]; then
          ok=0
          WHY="${WHY:+$WHY; }the certificate expires in $days days (under $CERT_MIN_DAYS)"
        else
          cert="  cert ${days}d"
        fi
      fi
      ;;
  esac
  if [ "$ok" = 1 ]; then
    printf 'ok    %s  %.3fs  %s%s\n' "$CODE" "$SECS" "$url" "$cert"
  else
    printf 'FAIL  %s  %.3fs  %s  %s\n' "$CODE" "$SECS" "$url" "$WHY"
    failures="${failures}  $url: $WHY"$'\n'
  fi
done <<<"$TARGETS"

if [ -n "$failures" ]; then
  printf '\n%s endpoint(s) checked, FAILED:\n%s' "$checked" "$failures"
  exit 1
fi
printf '\nall %s endpoint(s) passed\n' "$checked"
