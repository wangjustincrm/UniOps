#!/usr/bin/env bash
# The demo on this machine, to look at in a browser: ./dev.sh up | down | status | sync
#   database  PostgreSQL 15 in a container, data in the docker volume udemo-dev-pgdata (synthetic data only)
#   api       the demo backend in a python:3.12 container, 127.0.0.1:${DEMO_API_PORT:-8799}
#   web       Vite in a node:22 container, published on :${DEMO_WEB_PORT:-5199} (/api proxied to the api)
#   sync      after a change in base/web: copies it into web/node_modules (npm installs a copy, as with the shell, and
#             does not refresh it) and restarts Vite
# Phase 0: no login (a person is picked in the page). Synthetic data only; never point it at a real database.
# Network zones (P1.1b §10): PLACEHOLDERS, not the office's ranges — "intranet" is DEMO_NETWORK_ZONES (default
# intranet=10.10.0.0/16) and the trusted proxy is this stack's docker network (Vite forwards the browser's address).
# The page's "Network (demo)" picker fakes the address (X-Demo-Client-IP) or leaves the real one.
# Login-as (P1.1b slice 4) is on here (IDENTITY_IMPERSONATION=1): demo only, off wherever the environment says nothing.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="$(cd "$HERE/../base/backend" && pwd)"
STATE="$HERE/.devstack"; mkdir -p "$STATE"
NET=udemo-dev; PG=udemo-dev-pg; API=udemo-dev-api; WEB=udemo-dev-web; VOL=udemo-dev-pgdata
API_PORT="${DEMO_API_PORT:-8799}"; WEB_PORT="${DEMO_WEB_PORT:-5199}"

stop_web() {
  docker rm -f "$WEB" >/dev/null 2>&1 || true
}

down() {
  stop_web
  docker rm -f "$API" "$PG" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  echo "[dev.sh] down (data kept in volume $VOL; 'docker volume rm $VOL' to forget it)"
}

sync_base() {
  rsync -a --delete "$HERE/../base/web/src/platform-ui/" "$HERE/web/node_modules/@uniops/base-ui/src/platform-ui/"
  cp "$HERE/../base/web/package.json" "$HERE/web/node_modules/@uniops/base-ui/package.json"
}

start_web() {
  stop_web
  # Vite's dep cache keeps the old browserHash (?v=), so browsers keep the old base-ui modules (cached immutable): a
  # synced base-ui then fails with "does not provide an export named ..." (12-16). A fresh cache = a new hash.
  rm -rf "$HERE/web/node_modules/.vite"
  # In a container like the api: a port Docker publishes is reachable from the office network (the host's firewall
  # stops a port a host process opens). node:22-slim = the host's Node and glibc, so node_modules' native parts load.
  docker run -d --name "$WEB" --network "$NET" --user "$(id -u):$(id -g)" -p "$WEB_PORT:$WEB_PORT" \
    -e HOME=/tmp -e DEMO_API_URL="http://$API:8000" -e DEMO_WEB_PORT="$WEB_PORT" \
    -v "$HERE/web:/web" -w /web node:22-slim node_modules/.bin/vite >/dev/null
  timeout 60 bash -c "until curl -sf -o /dev/null http://127.0.0.1:$WEB_PORT/; do sleep 0.5; done" || { docker logs --tail 20 "$WEB"; exit 1; }
}

up() {
  down >/dev/null
  [ -f "$STATE/pg.pass" ] || od -An -N12 -tx1 /dev/urandom | tr -d ' \n' > "$STATE/pg.pass"
  export POSTGRES_PASSWORD; POSTGRES_PASSWORD="$(cat "$STATE/pg.pass")"
  docker network create "$NET" >/dev/null
  # DEV ONLY: placeholder zone, and the whole docker network trusted as proxies (Vite forwards the browser's address).
  # Never copy this to production: there TRUSTED_PROXIES names the edge proxy alone, and trusting a whole subnet lets
  # any container on it claim any client address.
  export NETWORK_ZONES="${DEMO_NETWORK_ZONES:-intranet=10.10.0.0/16}" TRUSTED_PROXIES
  TRUSTED_PROXIES="$(docker network inspect "$NET" -f '{{range .IPAM.Config}}{{.Subnet}},{{end}}')"
  docker run -d --name "$PG" --network "$NET" -e POSTGRES_PASSWORD -e POSTGRES_DB=base_demo \
    -v "$VOL:/var/lib/postgresql/data" postgres:15 >/dev/null
  timeout 90 bash -c "until docker exec '$PG' pg_isready -h 127.0.0.1 -U postgres -d base_demo -q; do sleep 0.5; done"
  export DEMO_DATABASE_URL="postgresql+asyncpg://postgres:${POSTGRES_PASSWORD}@${PG}:5432/base_demo"
  docker run -d --name "$API" --network "$NET" --user "$(id -u):$(id -g)" -p "127.0.0.1:$API_PORT:8000" \
    -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PIP_NO_CACHE_DIR=1 -e DEMO_DATABASE_URL -e DEMO_DEV_IDENTITY=1 \
    -e NETWORK_ZONES -e TRUSTED_PROXIES -e IDENTITY_IMPERSONATION=1 \
    -e PYTHONPATH=/base:/work -v "$BASE:/base:ro" -v "$HERE/backend:/work" -w /work \
    python:3.12-slim bash scripts/in_container.sh --serve >/dev/null
  echo "[dev.sh] waiting for the api (the first start builds its venv)"
  timeout 300 bash -c "until curl -sf -o /dev/null -H 'X-Demo-User: ray' http://127.0.0.1:$API_PORT/api/v1/me; do sleep 1; done" \
    || { docker logs --tail 40 "$API"; exit 1; }
  sync_base
  start_web
  echo "[dev.sh] up: http://$(hostname -I | awk '{print $1}'):$WEB_PORT/"
}

status() {
  docker ps --filter "name=udemo-dev" --format '{{.Names}} {{.Status}} {{.Ports}}'
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  status) status ;;
  sync) sync_base; start_web; echo "[dev.sh] base UI synced, web restarted" ;;
  *) echo "usage: $0 up|down|status|sync"; exit 2 ;;
esac
