#!/bin/bash
# Runs deploy.sh for real against a fake docker and aws (server/test/): no root, no AWS, no containers. Every scenario
# builds a small world (the fake docker's state and the machine's directories, under a temp dir), runs the script and
# checks what it did: the order of its docker calls and the state they left. deploy.sh keeps the machine's real paths;
# the copy that runs here has /etc/showbug and /var/lib/showbug pointed into the world.
#   bash infra/aws/server/test-deploy.sh       DEBUG=1 shows every run's output, DEBUG=2 its docker calls too,
#                                              BASH_BIN=/path/to/bash picks the bash, DEPLOY_SH=/path tests another copy of the script
# Needs jq and python3. Exits 1 if anything fails. The temp dir and the one helper process go away on exit.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
FIX="$HERE/test"
FAKE_PY="$(python3 -c 'import sys; print(sys.executable)')"   # absolute, so a version-manager shim does not slow each docker call
export FAKE_PY
PATH="$FIX/bin:$PATH"
T="$(mktemp -d "${TMPDIR:-/tmp}/showbug-deploy-test.XXXXXX")"
SERVER_PID=""
cleanup() {
  if [ -n "$SERVER_PID" ]; then kill "$SERVER_PID" 2>/dev/null; fi
  rm -rf "$T"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

PASS=0 FAIL=0
ok() { PASS=$((PASS + 1)); printf '    ok    %s\n' "$1"; }
bad() { FAIL=$((FAIL + 1)); printf '    FAIL  %s\n' "$1"; }
check() { local what="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$what"; else bad "$what"; fi; }
step() { printf '\n%s\n' "$1"; }

# --- a world, and one run of deploy.sh in it ------------------------------------------------------------------
W="" RUN=0 START=0 RC=0 OUT="" ERR=""
new_world() {
  W="$T/$1"
  RUN=0
  mkdir -p "$W/bundle/api/app" "$W/bundle/server" "$W/etc" "$W/var" "$W/state"
  cp "$HERE/Caddyfile" "$W/bundle/server/"
  if [ -f "$HERE/caddy.Dockerfile" ]; then cp "$HERE/caddy.Dockerfile" "$W/bundle/server/"; fi   # a Caddy image built on the box
  sed -e "s#/etc/showbug#$W/etc#g" -e "s#/var/lib/showbug#$W/var#g" "${DEPLOY_SH:-$HERE/deploy.sh}" > "$W/bundle/server/deploy.sh"
  if grep -q -E '/(etc|var/lib)/showbug' "$W/bundle/server/deploy.sh"; then
    echo "deploy.sh uses a state path this test does not move into the world: it would touch the real machine" >&2
    exit 2
  fi
  echo 'FROM scratch' > "$W/bundle/api/Dockerfile"
  : > "$W/state/calls.log"
  export FAKE_STATE="$W/state"
  unset FAKE_FAIL FAKE_BUILD_FAIL FAKE_MIGRATE_FAIL FAKE_CADDY_INVALID FAKE_FLOCK_BUSY FAKE_S3_MISSING
  set_code v0
}
set_code() { echo "$1" > "$W/bundle/api/app/version"; export FAKE_WEB_CONTENT="$1"; }   # the API's code, and the web image the bucket holds
deploy() {  # [env] [web|noweb]; leaves RC, OUT, ERR and START (how many calls came before this run)
  RUN=$((RUN + 1))
  OUT="$W/run$RUN.out"
  ERR="$W/run$RUN.err"
  START=$(($(wc -l < "$W/state/calls.log")))
  "${BASH_BIN:-bash}" "$W/bundle/server/deploy.sh" "${1:-dev}" test-bucket 1-2-3-4.sslip.io "${2:-web}" > "$OUT" 2> "$ERR"
  RC=$?
  if [ -n "${DEBUG:-}" ]; then sed 's/^/        | /' "$OUT" "$ERR"; fi
  if [ "${DEBUG:-}" = 2 ]; then calls | cut -c1-170 | sed 's/^/        > /'; fi
  if grep -q 'fake docker: unsupported' "$OUT" "$ERR"; then
    bad "deploy.sh made a docker call the fake does not know: $(grep -h 'fake docker: unsupported' "$OUT" "$ERR" | head -n 1)"
  fi
  if calls | grep -q -E '^docker logs'; then bad "deploy.sh ran docker logs: its output is public"; fi
}
from_base() {  # name: a new world that starts where the base ended (v1 live, v0 -prev)
  new_world "$1"
  set_code v1
  cp -R "$T/base/state/." "$W/state/"
  cp -R "$T/base/etc/." "$W/etc/"
  cp -R "$T/base/var/." "$W/var/"
  : > "$W/state/calls.log"
}

# --- reading what happened ------------------------------------------------------------------------------------
fd() { "$FIX/bin/docker" "$@"; }   # the fake itself: to set things up and to read its state
snap() { fd _snapshot; }
cont_image() { snap | awk -v n="$1" '$1 == "container" && $2 == n { print $3 }'; }
cont_status() { snap | awk -v n="$1" '$1 == "container" && $2 == n { print $4 }'; }
tag_image() { snap | awk -v t="$1" '$1 == "tag" && $2 == t { print $3 }'; }
has_image() { snap | awk -v i="$1" '$1 == "image" && $2 == i { f = 1 } END { exit !f }'; }
canon() { snap | grep -E '^container (api|worker|web)-dev '; }   # the containers Caddy knows by name
tags() { echo "$(tag_image showbug-api:dev)$(tag_image showbug-api:dev-prev)$(tag_image showbug-web:dev)$(tag_image showbug-web:dev-prev)"; }
candidate_tags() { echo "$(tag_image showbug-api:dev-new)$(tag_image showbug-web:dev-new)"; }
leftovers() { snap | grep -qE '^container [a-z0-9-]*-(new|old) '; }
failed_any() { snap | grep -qE '^container [a-z0-9-]*-failed '; }
kept() { [ "$(snap | grep -c -E '^container (api|worker|web)-dev-failed [^ ]+ exited no$')" = 3 ]; }   # stopped, and Docker will not restart them
failed_images() { echo "$(cont_image api-dev-failed)$(cont_image worker-dev-failed)$(cont_image web-dev-failed)"; }
api_id() { local d="$T/hash"; rm -rf "$d"; cp -R "$W/bundle/api" "$d"; echo "$1" > "$d/app/version"; fd _hash "$d"; }   # the image id a build of that code gets
web_id() { fd _webid "$1"; }
mode_of() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
calls() { tail -n +"$((START + 1))" "$W/state/calls.log"; }   # this run's docker calls
at() { calls | grep -n -m1 -E -- "$1" | cut -d: -f1; }       # the first call matching, by position
last_at() { calls | grep -n -E -- "$1" | tail -n 1 | cut -d: -f1; }
called() { calls | grep -q -E -- "$1"; }
before() { local a b; a="$(at "$1")"; b="$(at "$2")"; [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]; }
touched_canonical() { calls | grep -E '^docker (rename|stop|rm) ' | grep -q -E '(^| )(api|worker|web)-dev( |$)'; }
logopts_ok() {  # every `docker run -d` of this run rotates its log, and there are at least $1 of them
  calls | awk -v min="$1" '
    /^docker run / && / -d / {
      n++
      if (!index($0, "--log-driver json-file") || !index($0, "--log-opt max-size=10m") || !index($0, "--log-opt max-file=3")) bad++
    }
    END { if (n >= min && !bad) exit 0; exit 1 }'
}
same() { [ -n "$1" ] && [ "$1" = "$2" ]; }
absent() { [ -z "$1" ]; }
not() { ! "$@"; }
says() { grep -q -F -- "$1" "$OUT" "$ERR"; }
no_secret() { ! grep -q 'CANARY-' "$OUT" "$ERR" "$W/state/calls.log"; }   # the secrets hold CANARY-* values (test/bin/aws)
no_container_log() { ! grep -q 'LOG-CANARY' "$OUT" "$ERR"; }             # and every fake container's log holds LOG-CANARY
ran() { [ "$RC" -eq 0 ]; }
failed() { [ "$RC" -ne 0 ]; }

# =====================================================================================================================
step "a first deploy: nothing exists yet"
new_world first
set_code v1
deploy
check "it succeeds" ran
for n in api-dev worker-dev web-dev caddy; do check "$n is running" [ "$(cont_status "$n")" = running ]; done
check "no new or set-aside container is left" not leftovers
check "the API and the worker run the image that was built" same "$(cont_image api-dev)$(cont_image worker-dev)" "$(tag_image showbug-api:dev)$(tag_image showbug-api:dev)"
check "there is no -prev yet" absent "$(tag_image showbug-api:dev-prev)$(tag_image showbug-web:dev-prev)"
check "no candidate tag is left" absent "$(candidate_tags)"
check "nothing is renamed away: there was no old container" not called 'rename (api|worker|web)-dev (api|worker|web)-dev-old'
check "api, worker, web and Caddy all rotate their logs" logopts_ok 4
check "api.env and web.env are root-only" [ "$(mode_of "$W/etc/dev/api.env")$(mode_of "$W/etc/dev/web.env")" = 600600 ]
check "api.env holds the secret's values" grep -q 'CANARY-DB-PASSWORD' "$W/etc/dev/api.env"
check "a fixed name in the secret does not win" not grep -q 'must-not-reach' "$W/etc/dev/api.env" "$W/etc/dev/web.env"
check "web.env gives the web its public URLs at run time (the image bakes in none)" \
  grep -qxF -e 'SITE_URL=https://dev.showbugai.com' "$W/etc/dev/web.env"
check "and the API's, as browsers reach it" grep -qxF -e 'PUBLIC_API_URL=https://dev-api.showbugai.com' "$W/etc/dev/web.env"
check "no secret value is printed or on a command line" no_secret
S1="$(snap)"
deploy
check "the same deploy again succeeds" ran
check "and leaves exactly the same state" same "$(snap)" "$S1"

# =====================================================================================================================
step "an update, every container answers: v0 -> v1 -> v2"
new_world update
set_code v0
deploy
set_code v1
deploy
A0="$(api_id v0)" A1="$(api_id v1)" A2="$(api_id v2)"
W0="$(web_id v0)" W1="$(web_id v1)" W2="$(web_id v2)"
check "after v1, v0 is kept as -prev" same "$(tag_image showbug-api:dev-prev)" "$A0"
cp "$W/state/readyz-code.py" "$T/readyz-code.py"
mkdir "$T/base"
cp -R "$W/state" "$W/etc" "$W/var" "$T/base/"   # where the other scenarios start: v1 live, v0 -prev
set_code v2
deploy
check "the update succeeds" ran
check "the candidate is built under -new" called 'build -q -t showbug-api:dev-new '
check "migrations run with the new image after the build" before 'build -q -t showbug-api:dev-new' 'run --rm .*showbug-api:dev-new python -c'
check "and before the new containers start" before 'run --rm .*showbug-api:dev-new python -c' 'run -d .*--name api-dev-new '
check "the new API is asked /readyz" before 'run -d .*--name api-dev-new ' 'exec api-dev-new python -c .*/readyz'
check "every new container answers before anything running is touched" \
  [ "$(last_at 'exec (api|worker|web)-dev-new ')" -lt "$(at 'rename api-dev api-dev-old')" ]
check "the old API is set aside, then the new one takes the name" before 'rename api-dev api-dev-old' 'rename api-dev-new api-dev'
check "the old containers stop only after the web is switched too" before 'rename web-dev-new web-dev' 'stop -t 30 api-dev-old worker-dev-old web-dev-old'
check "the old containers are then removed" before 'stop -t 30 api-dev-old' 'rm -f api-dev-old worker-dev-old web-dev-old'
check "the API is asked /readyz again by its own name" before 'rename api-dev-new api-dev' 'exec api-dev python -c .*/readyz'
check "Caddy reaches the API by name" called 'exec caddy wget -q -T 3 -O /dev/null http://api-dev:8000/readyz'
check "Caddy reaches the web by name" called 'exec caddy wget -q -T 3 -O /dev/null http://web-dev:3000/login'
check "-prev is only set once every check has passed" before 'exec caddy wget .*web-dev:3000' "tag $A1 showbug-api:dev-prev"
check "the API and the worker run v2" same "$(cont_image api-dev)$(cont_image worker-dev)" "$A2$A2"
check "the web runs v2" same "$(cont_image web-dev)" "$W2"
check "the live tags are v2" same "$(tag_image showbug-api:dev)$(tag_image showbug-web:dev)" "$A2$W2"
check "the -prev tags are v1" same "$(tag_image showbug-api:dev-prev)$(tag_image showbug-web:dev-prev)" "$A1$W1"
check "no candidate tag is left" absent "$(candidate_tags)"
check "v0, two versions back, was pruned" not has_image "$A0"
check "v1, the previous version, was not" has_image "$A1"
check "no new, set-aside or failed container is left" not leftovers
check "and no failed one" not failed_any
check "api, worker and web rotate their logs" logopts_ok 3
check "docker logs is never run" not called '^docker logs'
check "no secret value is printed or on a command line" no_secret
S2="$(snap)"
deploy
check "deploying v2 again succeeds" ran
check "and changes nothing: the unchanged image does not push v1 out of -prev" same "$(snap)" "$S2"

# =====================================================================================================================
step "a new container never answers: nothing that runs is touched"
for victim in api-dev-new worker-dev-new web-dev-new; do
  from_base "gate-$victim"
  set_code v2
  CANON="$(canon)"
  FAKE_FAIL="$victim" deploy
  check "$victim: the deploy fails" failed
  check "$victim: no running container is renamed, stopped or removed" not touched_canonical
  check "$victim: the three containers are exactly as they were" same "$(canon)" "$CANON"
  check "$victim: no new or set-aside container is left running" not leftovers
  check "$victim: the new containers are kept, stopped, as -failed" kept
  check "$victim: and they are the new version" same "$(failed_images)" "$A2$A2$W2"
  check "$victim: the live and -prev tags are as they were" same "$(tags)" "$A1$A0$W1$W0"
  check "$victim: one status line says which container and its state" says "$victim: NOT healthy (state=running health=none exit=0 restarts=0)"
  check "$victim: docker logs is never run" not called '^docker logs'
  check "$victim: no secret is printed" no_secret
  check "$victim: no container log is printed" no_container_log
done
step "the next deploy after that failure"
deploy
check "it succeeds" ran
check "the failed containers are gone" not failed_any
check "everything runs v2" same "$(cont_image api-dev)$(cont_image worker-dev)$(cont_image web-dev)" "$A2$A2$W2"
check "the live tags are v2 and -prev is v1, a stale -new tag notwithstanding" same "$(tags)" "$A2$A1$W2$W1"
check "no candidate tag is left" absent "$(candidate_tags)"

# =====================================================================================================================
rolled_back() {  # scenario name, what fails, the FAKE_FAIL rule for it
  step "after the takeover: $2"
  from_base "after-$1"
  set_code v2
  CANON="$(canon)"
  FAKE_FAIL="$3" deploy
  check "the deploy fails" failed
  check "it says it rolled back" says "rolled back to the previous version"
  check "the previous images run again under the canonical names" same "$(canon)" "$CANON"
  check "they were started from the previous image" called "run -d .*--name api-dev .*$A1"
  check "the previous image was not rebuilt" not called 'build .*dev-prev'
  check "the new containers are kept, stopped, as -failed" kept
  check "and they are the new version" same "$(failed_images)" "$A2$A2$W2"
  check "the live and -prev tags are untouched: they move only after success" same "$(tags)" "$A1$A0$W1$W0"
  check "no new or set-aside container is left running" not leftovers
  check "the rollback's containers rotate their logs too" logopts_ok 6
  check "docker logs is never run" not called '^docker logs'
  check "no secret is printed" no_secret
  check "no container log is printed" no_container_log
}
rolled_back api "the new API fails /readyz under its own name" "api-dev@$A2"
rolled_back worker "the new worker's heartbeat fails" "worker-dev@$A2"
rolled_back web "the new web fails" "web-dev@$W2"
rolled_back route-api "Caddy cannot reach the API by name" "route:api-dev"
rolled_back route-web "Caddy cannot reach the web by name" "route:web-dev"

step "after the takeover of a first deploy: there is nothing to go back to"
new_world firstfail
set_code v1
FAKE_FAIL="api-dev@$A1" deploy
check "the deploy fails" failed
check "it says there is no previous version" says "no previous version to go back to"
check "what it started is left running, for inspection" [ "$(cont_status api-dev)" = running ]

# =====================================================================================================================
step "a deploy that fails before anything starts changes nothing"
EARLY="FAKE_BUILD_FAIL=showbug-api FAKE_MIGRATE_FAIL=1 FAKE_S3_MISSING=1"
if grep -q 'caddy validate' "${DEPLOY_SH:-$HERE/deploy.sh}"; then EARLY="$EARLY FAKE_CADDY_INVALID=1"; fi   # a script that checks the Caddyfile first
for how in $EARLY; do
  from_base "early-${how%%=*}"
  set_code v2
  CANON="$(canon)"
  export "${how?}"
  deploy
  unset "${how%%=*}"
  check "$how: the deploy fails" failed
  check "$how: no container is started" not called '^docker run -d'
  check "$how: nothing running is renamed, stopped or removed" not touched_canonical
  check "$how: the three containers are exactly as they were" same "$(canon)" "$CANON"
  check "$how: no candidate tag is left" absent "$(candidate_tags)"
  check "$how: the live and -prev tags are as they were" same "$(tags)" "$A1$A0$W1$W0"
done

step "an API-only deploy (noweb) restarts the web on its image and moves no web tag"
from_base noweb
set_code v2
deploy dev noweb
check "it succeeds" ran
check "no web image is loaded" not called '^docker load'
check "the web is replaced anyway, so it reads the new env file" called 'run -d .*--name web-dev-new '
check "on the same image" same "$(cont_image web-dev)" "$W1"
check "the API is v2" same "$(cont_image api-dev)" "$A2"
check "and its -prev is v1" same "$(tag_image showbug-api:dev-prev)" "$A1"
check "the web tags did not move" same "$(tag_image showbug-web:dev)$(tag_image showbug-web:dev-prev)" "$W1$W0"

step "a deploy that was killed half way is repaired by the next one"
from_base crash
set_code v2
fd rename api-dev api-dev-old                                                                                # killed between the two renames
fd run -d --name worker-dev-new --network showbug-dev --env-file "$W/etc/dev/api.env" "$A1" python -m app.worker > /dev/null   # and left a candidate
deploy
check "the next deploy succeeds" ran
check "it gives the old API its name back before building anything" before 'rename api-dev-old api-dev' 'build .*showbug-api:dev-new'
check "everything now runs v2" same "$(cont_image api-dev)$(cont_image worker-dev)" "$A2$A2"
check "and nothing is left over" not leftovers

step "two deploys of one environment do not run at once"
new_world lock
set_code v1
FAKE_FLOCK_BUSY=1 deploy
check "the second one refuses" failed
check "and says why" says "another deploy of dev is running"
check "and does not touch docker at all" [ "$(calls | wc -l | tr -d ' ')" = 0 ]

# =====================================================================================================================
step "the readiness check the gate runs, against a real /readyz"
serve() {  # mode: an HTTP server that answers like the API would, on a free port
  rm -f "$T/port"
  "$FAKE_PY" "$FIX/readyz_server.py" "$1" "$T/port" &
  SERVER_PID=$!
  for _ in $(seq 1 100); do [ -s "$T/port" ] && break; /bin/sleep 0.05; done
  PORT="$(cat "$T/port")"
}
asks() { "$FAKE_PY" -c "$(sed "s/127.0.0.1:8000/127.0.0.1:$PORT/" "$T/readyz-code.py")"; }
stop_serving() { kill "$SERVER_PID"; wait "$SERVER_PID" 2>/dev/null; SERVER_PID=""; }
serve ok
check "200 with ok:true passes" asks
stop_serving
serve down
check "503 fails" not asks
stop_serving
serve notok
check "200 with ok:false fails" not asks
stop_serving
serve empty
check "200 without ok fails" not asks
stop_serving
check "nothing listening fails" not asks

# =====================================================================================================================
step "the scripts"
check "bash -n: deploy.sh" bash -n "$HERE/deploy.sh"
check "bash -n: this script" bash -n "$0"
if command -v shellcheck >/dev/null 2>&1; then
  check "shellcheck: deploy.sh, this script and the fake commands" shellcheck "$HERE/deploy.sh" "$0" "$FIX"/bin/*
else
  echo "    skip  shellcheck is not installed"
fi

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
