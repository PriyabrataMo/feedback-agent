#!/bin/bash
# Runs scripts/builds.sh against a fake bucket (a temp directory, scripts/test-builds/aws): which build an empty input
# picks, what the promotion check refuses, and what a recorded deploy writes. No AWS.
#   bash scripts/test-builds.sh        Needs jq. Exits 1 if anything fails.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/showbug-builds-test.XXXXXX")"
trap 'rm -rf "$T"' EXIT
export PATH="$HERE/test-builds:$PATH" FAKE_BUCKET_DIR="$T/bucket" BUCKET=test-bucket AWS_ACCESS_KEY_ID=fake GITHUB_ACTOR=tester
B="$FAKE_BUCKET_DIR"

PASS=0 FAIL=0
check() { local what="$1"; shift; if "$@" >/dev/null 2>&1; then PASS=$((PASS + 1)); echo "    ok    $what"; else FAIL=$((FAIL + 1)); echo "    FAIL  $what"; fi; }
not() { ! "$@"; }
is() { [ "$1" = "$2" ]; }
builds() { bash "$HERE/builds.sh" "$@"; }
build() {  # number, branch: a build with its manifest
  mkdir -p "$B/builds/$1"
  : > "$B/builds/$1/api.tar.gz"; : > "$B/builds/$1/web.tar.gz"
  jq -n --argjson n "$1" --arg b "$2" '{build: $n, commit: ("c0ffee" + ($n | tostring)), branch: $b, is_branch_build: ($b != "main"),
    subject: "feat: build \($n)", created_at: "2026-11-29T10:00:00Z", sha256: {api: "x", web: "y"}}' > "$B/builds/$1/manifest.json"
}
pass() { mkdir -p "$B/builds/$1/passed"; : > "$B/builds/$1/passed/$2"; }   # number, env-component

build 10 main; pass 10 dev-api; pass 10 dev-web; pass 10 preprod-api; pass 10 preprod-web
build 11 main; pass 11 preprod-api                       # only its API passed preprod
build 12 feat/x                                           # a branch build
mkdir -p "$B/builds/13"; : > "$B/builds/13/api.tar.gz"     # cut short: no manifest, so no build
build 14 main

echo "pick: what an empty build input means"
check "dev: the newest main build, not the build without a manifest" is "$(builds pick dev both)" 14
check "preprod: the same" is "$(builds pick preprod both)" 14
check "prod, both: the newest that passed preprod for both" is "$(builds pick prod both)" 10
check "prod, api: the newest whose API passed preprod" is "$(builds pick prod api)" 11
rm -rf "$B/builds"; mkdir -p "$B/builds"
check "nothing passed preprod: prod picks nothing" not builds pick prod both
build 10 main; pass 10 dev-api; pass 10 dev-web; pass 10 preprod-api; pass 10 preprod-web
build 11 main; pass 11 preprod-api
build 12 feat/x
mkdir -p "$B/builds/13"
build 14 main

echo "check: may that build go there"
check "dev takes a branch build" builds check dev 12 both
check "preprod refuses it" not builds check preprod 12 both
check "prod refuses it" not builds check prod 12 both
check "prod takes a build that passed preprod" builds check prod 10 both
check "prod takes the API of a build whose API passed preprod" builds check prod 11 api
check "but not its web" not builds check prod 11 web
check "nor both" not builds check prod 11 both
check "prod refuses a build that never ran on preprod" not builds check prod 14 both
check "a build without a manifest does not exist" not builds check dev 13 both
check "nor does one never made" not builds check dev 99 both
check "a matching commit passes" builds check dev 14 both c0ffee14
check "another commit is refused" not builds check dev 14 both deadbeef
check "a build number that is not a number is refused" not builds check dev 1x both
check "unknown components are refused" not builds check dev 14 all
builds check prod 11 both 2> "$T/err"
check "a refusal says why" grep -q 'has not passed preprod for web' "$T/err"

echo "record: after a passed smoke check"
check "nothing recorded yet" is "$(builds current dev)" "api=none web=none"
builds record dev 14 both > /dev/null
check "passed markers for both components" test -f "$B/builds/14/passed/dev-api" -a -f "$B/builds/14/passed/dev-web"
check "environments/dev.json says what runs" is "$(builds current dev)" "api=14 web=14"
builds record dev 11 web > /dev/null
check "a web-only deploy moves only the web" is "$(builds current dev)" "api=14 web=11"
check "and marks only the web passed" test ! -e "$B/builds/11/passed/dev-api" -a -f "$B/builds/11/passed/dev-web"
check "the deploys are listed newest first" is "$(jq -r '[.deploys[].build] | join(",")' "$B/environments/dev.json")" "11,14"
FORCED=true builds record dev 12 api > /dev/null
check "a forced deploy is recorded as forced" is "$(jq -r '.deploys[0].forced' "$B/environments/dev.json")" true
for _ in $(seq 1 25); do builds record dev 14 api > /dev/null; done
check "only the last 20 deploys are kept" is "$(jq '.deploys | length' "$B/environments/dev.json")" 20

echo "list"
builds list > "$T/list"
check "shows builds that exist, newest first" is "$(awk 'NR > 1 && $1 ~ /^[0-9]+$/ { printf "%s ", $1 }' "$T/list")" "14 12 11 10 "
check "shows where a build passed" grep -qE '^10 .* dev preprod$' "$T/list"
check "and a single component" grep -qE '^11 .* preprod-api$' "$T/list"
check "and the branch" grep -qE '^12 .* feat/x ' "$T/list"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
