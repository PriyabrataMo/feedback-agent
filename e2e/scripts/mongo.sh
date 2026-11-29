#!/usr/bin/env bash
# A throwaway single-node MongoDB replica set for the e2e run (the API uses transactions, which need one).
#   mongo.sh up     start it if it is not running, then empty the e2e databases
#   mongo.sh down   remove it
# E2E_MONGO_CONTAINER names the container (default showbug-e2e-mongo): give each run its own when several share a machine,
# or a second run reuses the first one's container and empties its databases.
# The member host equals the published port, so a plain `?replicaSet=rs0` URI works from the host.
set -euo pipefail

NAME="${E2E_MONGO_CONTAINER:-showbug-e2e-mongo}"
PORT="${E2E_MONGO_PORT:-27115}"
DB="${E2E_MONGODB_DB:-showbug_e2e}"

# HOME=/tmp: mongosh keeps its state in ~/.mongodb, which in this image is /data/db/.mongodb. During startup the image's
# entrypoint chowns /data/db, and a mongosh lock file vanishing under it makes the entrypoint exit, killing the container.
m() { docker exec -e HOME=/tmp "$NAME" mongosh --quiet --port "$PORT" --eval "$1"; }

# wait_for WHAT JS: retry the mongosh expression JS until it exits 0, for at most 60 seconds.
wait_for() {
  local i
  for i in $(seq 1 60); do
    m "$2" >/dev/null 2>&1 && return 0
    sleep 1
  done
  echo "mongo: no $1 within 60 s" >&2
  docker logs "$NAME" 2>&1 | tail -n 20 >&2
  exit 1
}

case "${1:-up}" in
  up)
    if ! docker ps --format '{{.Names}}' | grep -qx "$NAME"; then
      docker rm -f "$NAME" >/dev/null 2>&1 || true
      docker run -d --name "$NAME" -p "127.0.0.1:$PORT:$PORT" mongo:8.0 --replSet rs0 --bind_ip_all --port "$PORT" >/dev/null
    fi
    wait_for "server" 'quit(db.adminCommand({ ping: 1 }).ok === 1 ? 0 : 1)'
    m "try { rs.status() } catch (e) { rs.initiate({ _id: 'rs0', members: [{ _id: 0, host: '127.0.0.1:$PORT' }] }) }" >/dev/null
    wait_for "primary" 'quit(db.hello().isWritablePrimary ? 0 : 1)'
    m "['$DB', '${DB}_waitlist'].forEach((name) => db.getSiblingDB(name).dropDatabase())" >/dev/null
    ;;
  down)
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    ;;
  *)
    echo "usage: mongo.sh up|down" >&2
    exit 2
    ;;
esac
