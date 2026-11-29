#!/bin/bash
# Builds in the storage bucket, and the rules for which build an environment may run (docs/releasing.md).
#   scripts/builds.sh list [count]                          recent builds: number, commit, subject, branch, envs passed
#   scripts/builds.sh current <env>                         what runs there now, per component: api=12 web=11
#   scripts/builds.sh pick <env> <both|api|web>             the build an empty build input means (prints the number)
#   scripts/builds.sh check <env> <build> <both|api|web> [commit]   may that build go there? exit 1 and say why if not
#   scripts/builds.sh record <env> <build> <both|api|web>   after a smoke check passed: passed markers, environments/<env>.json
# Local: AWS_PROFILE=personal3 scripts/builds.sh list. CI: the deploy role's credentials. BUCKET skips the stack lookup.
#
# The layout (build.yml writes builds/<N>/, the deploys write the rest):
#   builds/<N>/{api,web}.tar.gz, builds/<N>/manifest.json   a build without manifest.json does not exist
#   builds/<N>/passed/<env>-<component>                      empty: that component of the build passed <env>'s smoke check
#   environments/<env>.json                                  what runs now per component, and the last 20 deploys
set -euo pipefail

[ -n "${AWS_PROFILE:-}" ] || [ -n "${AWS_ACCESS_KEY_ID:-}" ] || { echo "set AWS_PROFILE (the personal account profile) or export AWS credentials" >&2; exit 1; }
export AWS_REGION="${AWS_REGION:-ap-south-1}"
unset AWS_DEFAULT_PROFILE

BUCKET="${BUCKET:-$(aws cloudformation describe-stacks --stack-name showbug-storage \
  --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)}"
[ -n "$BUCKET" ] && [ "$BUCKET" != None ] || { echo "bucket not found" >&2; exit 1; }

die() { echo "$*" >&2; exit 1; }
env_ok() { case "$1" in dev|preprod|prod) ;; *) die "unknown environment: $1" ;; esac; }
components_of() {  # both|api|web -> the component names, one per line
  case "$1" in both) printf 'api\nweb\n' ;; api|web) echo "$1" ;; *) die "components must be both, api or web, not: $1" ;; esac
}
build_ok() { [[ "$1" =~ ^[1-9][0-9]*$ ]] || die "a build is a number, not: $1"; }

# Every key under builds/, listed once per run (load_keys, never in a subshell, or the list is lost) and paged through by
# the CLI. Small: four or five keys per build.
KEYS=""
load_keys() {
  KEYS="$(aws s3api list-objects-v2 --bucket "$BUCKET" --prefix builds/ --query 'Contents[].Key' --output text | tr '\t' '\n' | grep -vx None || true)"
}
keys() { printf '%s\n' "$KEYS"; }
# Builds that exist (they have a manifest), newest first.
builds() { keys | sed -n 's#^builds/\([0-9][0-9]*\)/manifest\.json$#\1#p' | sort -rn; }
has_key() { keys | grep -qxF "$1"; }
manifest() { aws s3 cp --only-show-errors "s3://$BUCKET/builds/$1/manifest.json" -; }
is_main() { [ "$(jq -r 'if has("is_branch_build") then .is_branch_build else .branch != "main" end' <<< "$1")" = false ]; }
passed() {  # build, env, components: every component passed that env
  local c
  for c in $(components_of "$3"); do has_key "builds/$1/passed/$2-$c" || return 1; done
}
env_json() {  # environments/<env>.json, or {} before the first deploy that wrote one
  aws s3 cp --only-show-errors "s3://$BUCKET/environments/$1.json" - 2>/dev/null || echo '{}'
}

cmd_list() {
  local count="${1:-15}" n m envs e c
  load_keys
  printf '%-6s %-8s %-24s %-20s %s\n' BUILD COMMIT BRANCH CREATED PASSED
  for n in $(builds | head -n "$count"); do
    m="$(manifest "$n")" || continue
    envs=""
    for e in dev preprod prod; do
      for c in api web; do has_key "builds/$n/passed/$e-$c" && envs="$envs $e-$c"; done
    done
    # A build that passed an env for both components shows the env alone.
    envs="$(sed -E 's/ (dev|preprod|prod)-api \1-web/ \1/g' <<< "$envs")"
    printf '%-6s %-8s %-24s %-20s %s\n' "$n" "$(jq -r '.commit[0:7]' <<< "$m")" "$(jq -r '.branch' <<< "$m" | cut -c1-24)" \
      "$(jq -r '.created_at // "" | .[0:16]' <<< "$m")" "${envs# }"
    printf '       %s\n' "$(jq -r '.subject // ""' <<< "$m" | cut -c1-90)"
  done
}

cmd_current() {
  env_ok "$1"
  env_json "$1" | jq -r '"api=\(.api.build // "none") web=\(.web.build // "none")"'
}

# Empty build input: prod takes the newest main build that passed preprod (for the components asked), dev and preprod
# the newest main build.
cmd_pick() {
  env_ok "$1"; components_of "$2" > /dev/null
  local n m
  load_keys
  for n in $(builds); do
    if [ "$1" = prod ]; then passed "$n" preprod "$2" || continue; fi
    m="$(manifest "$n")" || continue
    is_main "$m" || continue
    echo "$n"; return 0
  done
  if [ "$1" = prod ]; then die "no main build has passed preprod for $2 yet"; fi
  die "no main build exists yet"
}

cmd_check() {
  env_ok "$1"; build_ok "$2"; components_of "$3" > /dev/null
  local env="$1" n="$2" m c problems=0
  load_keys
  m="$(manifest "$n" 2>/dev/null)" || die "build $n does not exist: it has no builds/$n/manifest.json"
  [ "$(jq -r .build <<< "$m")" = "$n" ] || die "builds/$n/manifest.json names build $(jq -r .build <<< "$m")"
  if [ -n "${4:-}" ] && [ "$(jq -r .commit <<< "$m")" != "$4" ]; then
    die "build $n is commit $(jq -r .commit <<< "$m"), not $4"
  fi
  if [ "$env" != dev ] && ! is_main "$m"; then
    echo "build $n is a branch build ($(jq -r .branch <<< "$m")): only dev may run it" >&2; problems=1
  fi
  # Promotion: prod runs only what preprod smoke-checked, per component.
  if [ "$env" = prod ]; then
    for c in $(components_of "$3"); do
      has_key "builds/$n/passed/preprod-$c" || { echo "build $n has not passed preprod for $c" >&2; problems=1; }
    done
  fi
  return "$problems"
}

cmd_record() {
  env_ok "$1"; build_ok "$2"; components_of "$3" > /dev/null
  local env="$1" n="$2" m c now tmp
  m="$(manifest "$n")"
  for c in $(components_of "$3"); do
    aws s3api put-object --bucket "$BUCKET" --key "builds/$n/passed/$env-$c" --content-length 0 > /dev/null
  done
  now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  tmp="$(mktemp)"
  # One deploy job per environment at a time (the workflow's concurrency group), so read-modify-write is safe here.
  env_json "$env" | jq --arg env "$env" --argjson n "$n" --arg components "$3" --arg now "$now" \
    --arg commit "$(jq -r .commit <<< "$m")" --arg by "${GITHUB_ACTOR:-$(id -un)}" \
    --arg run "${RUN_URL:-}" --argjson forced "${FORCED:-false}" '
    . as $old
    | {build: $n, commit: $commit, deployed_at: $now} as $now_runs
    | {environment: $env}
      + {api: (if $components == "web" then $old.api else $now_runs end),
         web: (if $components == "api" then $old.web else $now_runs end)}
      + {deploys: ([{build: $n, components: $components, commit: $commit, at: $now, by: $by, run: $run, forced: $forced}]
                   + ($old.deploys // []))[0:20]}' > "$tmp"
  aws s3 cp --only-show-errors --content-type application/json "$tmp" "s3://$BUCKET/environments/$env.json"
  rm -f "$tmp"
  cmd_current "$env"
}

case "${1:-}" in
  list) shift; cmd_list "$@" ;;
  current) [ $# -eq 2 ] || die "usage: builds.sh current <env>"; cmd_current "$2" ;;
  pick) [ $# -eq 3 ] || die "usage: builds.sh pick <env> <both|api|web>"; cmd_pick "$2" "$3" ;;
  check) [ $# -ge 4 ] || die "usage: builds.sh check <env> <build> <both|api|web> [commit]"; cmd_check "$2" "$3" "$4" "${5:-}" ;;
  record) [ $# -eq 4 ] || die "usage: builds.sh record <env> <build> <both|api|web>"; cmd_record "$2" "$3" "$4" ;;
  *) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac
