#!/usr/bin/env bash
# The disposable development stack (DELIVERY_PLAN_v1 PR 1):
#   own Docker network; PostgreSQL 15 (ICU, tmpfs); Dex with two static test users; the API (uvicorn).
#   HTTPS end to end (PR 3a): a throw-away CA and a server certificate for the host address are made at `up`
#   (.devstack/tls); Dex and the API serve TLS with it; the API trusts the CA through PLATFORM_OIDC_CA_FILE.
#   At `up` the API container migrates, seeds, and binds admin@ (catalog.admin, notes.editor, requests.requester, requests.approver)
#   and viewer@ (catalog.viewer, requests.requester, sales.viewer); admin@ also holds sales.operator (customers)
#   by (issuer, subject); Dex's subject is derived from the static userID (see dex_subject).
#
#   scripts/dev.sh up      start, then run the checks below; prints the URLs
#   scripts/dev.sh check   /health 200; OIDC discovery reachable from this host AND from inside the API container,
#                          both naming exactly the configured issuer
#   scripts/dev.sh down    remove exactly this stack's containers and network (found by label), nothing else
#
# Every resource carries the label pcore.devstack=<id>; the id and the generated values live in .devstack/
# (git-ignored, mode 700). Test-user passwords are written to .devstack/users.txt and never printed.
# Never reads the host .env files. Synthetic data only: the database is on tmpfs and disappears with `down`.
# Overrides: PCORE_DEV_HOST (default: first address of `hostname -I`), PCORE_DEV_DEX_PORT (5596),
# PCORE_DEV_API_PORT (8796), PCORE_DEV_SESSION_IDLE_SECONDS (1800), PCORE_DEV_SESSION_ABSOLUTE_SECONDS (43200).
# The frontend (Vite) joins in PR 4, with platform-web.
set -Eeuo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
STATE="$HERE/.devstack"
LABEL=pcore.devstack

say() { echo "[dev.sh] $*"; }
die() { echo "[dev.sh] ERROR: $*" >&2; exit 1; }
rand() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }

load_state() {
  [ -f "$STATE/stack.env" ] || return 1
  # shellcheck disable=SC1091
  . "$STATE/stack.env"
}

check() {
  load_state || die "no stack (run: scripts/dev.sh up)"
  local ok=0
  local code
  code="$(curl -s --cacert "$STATE/tls/ca.crt" -o /dev/null -w '%{http_code}' --max-time 5 "$API_URL/health" || true)"
  if [ "$code" = 200 ]; then say "ok   /health 200 ($API_URL/health)"; else say "FAIL /health $code"; ok=1; fi

  local got
  got="$(curl -s --cacert "$STATE/tls/ca.crt" --max-time 5 "$ISSUER/.well-known/openid-configuration" \
         | python3 -I -c 'import json,sys; print(json.load(sys.stdin).get("issuer",""))' 2>/dev/null || true)"
  if [ "$got" = "$ISSUER" ]; then say "ok   discovery from this host names $ISSUER"
  else say "FAIL discovery from this host: got '${got}', want '$ISSUER'"; ok=1; fi

  if docker exec "$ID-api" /work/.venv-docker/bin/python -I /work/devstack/check_issuer.py; then :; else ok=1; fi
  local plain
  plain="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "${API_URL/https:/http:}/health" || true)"
  if [ "$plain" = 200 ]; then say "FAIL the API also answers plain HTTP"; ok=1
  else say "ok   the API answers HTTPS only (plain HTTP: $plain)"; fi
  return $ok
}

down() {
  if ! load_state; then
    say "no stack recorded in $STATE; nothing removed"
    return 0
  fi
  local ids
  ids="$(docker ps -aq --filter "label=$LABEL=$ID")"
  [ -z "$ids" ] || docker rm -f $ids >/dev/null
  docker network ls -q --filter "label=$LABEL=$ID" | xargs -r docker network rm >/dev/null
  docker volume ls -q --filter "label=$LABEL=$ID" | xargs -r docker volume rm >/dev/null
  local left
  left="$(docker ps -aq --filter "label=$LABEL=$ID" | wc -l)"
  [ "$left" = 0 ] || die "$left container(s) of $ID still present"
  rm -rf "$STATE"
  say "removed stack $ID (containers, network; tmpfs data gone)"
}

# Dex's ID-token subject for a static password user: base64url (no padding) of the protobuf
# IDTokenSubject{user_id = 1, conn_id = 2} with connector "local".
dex_subject() {
  python3 -I -c 'import base64, sys
uid, conn = sys.argv[1].encode(), b"local"
raw = b"\x0a" + bytes([len(uid)]) + uid + b"\x12" + bytes([len(conn)]) + conn
print(base64.urlsafe_b64encode(raw).rstrip(b"=").decode())' "$1"
}

# A CA and a server certificate for the host address, valid 2 days, never reused across stacks.
make_tls() {
  local host="$1" dir="$STATE/tls"
  mkdir -m 700 -p "$dir"
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -keyout "$dir/ca.key" -out "$dir/ca.crt" \
    -subj "/CN=pcore dev CA $ID" -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -keyout "$dir/server.key" -out "$dir/server.csr" -subj "/CN=$host" 2>/dev/null
  printf 'subjectAltName=IP:%s\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n' \
    "$host" > "$dir/server.ext"
  openssl x509 -req -in "$dir/server.csr" -CA "$dir/ca.crt" -CAkey "$dir/ca.key" -CAcreateserial -days 2 \
    -extfile "$dir/server.ext" -out "$dir/server.crt" 2>/dev/null
  rm -f "$dir/server.csr" "$dir/server.ext" "$dir/ca.srl" "$dir/ca.key"   # nothing more is ever signed
  chmod 644 "$dir/server.key" "$dir/server.crt" "$dir/ca.crt"   # read by Dex's own user; the folders stay 700
}

port_free() { ! ss -ltnH "( sport = :$1 )" | grep -q .; }

up() {
  if load_state; then die "stack $ID already recorded; run scripts/dev.sh down first"; fi
  command -v docker >/dev/null || die "docker not found"

  local host="${PCORE_DEV_HOST:-$(hostname -I | awk '{print $1}')}"
  local dex_port="${PCORE_DEV_DEX_PORT:-5596}" api_port="${PCORE_DEV_API_PORT:-8796}"
  port_free "$dex_port" || die "port $dex_port is in use (set PCORE_DEV_DEX_PORT)"
  port_free "$api_port" || die "port $api_port is in use (set PCORE_DEV_API_PORT)"

  ID="pcore-dev-$(rand 3)"
  ISSUER="https://$host:$dex_port/dex"
  API_URL="https://$host:$api_port"
  mkdir -m 700 -p "$STATE"
  cat > "$STATE/stack.env" <<STATE_EOF
ID=$ID
ISSUER=$ISSUER
API_URL=$API_URL
STATE_EOF
  trap 'say "up failed; removing $ID"; down' ERR
  make_tls "$host"

  local pg_pass client_secret admin_pw viewer_pw
  pg_pass="$(rand 12)"; client_secret="$(rand 16)"; admin_pw="$(rand 9)"; viewer_pw="$(rand 9)"
  umask 077
  printf 'admin@example.test  %s\nviewer@example.test %s\n' "$admin_pw" "$viewer_pw" > "$STATE/users.txt"

  local hashes
  hashes="$(docker run --rm --name "$ID-hash" -e A="$admin_pw" -e V="$viewer_pw" python:3.12-slim python -W ignore -c '
import crypt, os
for k in ("A", "V"):
    print(crypt.crypt(os.environ[k], crypt.mksalt(crypt.METHOD_BLOWFISH, rounds=1 << 10)))')"
  local admin_hash viewer_hash
  admin_hash="$(sed -n 1p <<<"$hashes")"; viewer_hash="$(sed -n 2p <<<"$hashes")"

  # Stable user ids: Dex derives the subject from userID, so seeds can bind (issuer, subject) to roles (D0-8).
  cat > "$STATE/dex.yaml" <<DEX_EOF
issuer: $ISSUER
storage:
  type: memory
web:
  https: 0.0.0.0:5556
  tlsCert: /etc/dex/tls/server.crt
  tlsKey: /etc/dex/tls/server.key
oauth2:
  skipApprovalScreen: true
enablePasswordDB: true
staticClients:
  - id: platform-dev
    name: Platform dev stack
    secret: $client_secret
    redirectURIs:
      - $API_URL/auth/callback
staticPasswords:
  - email: admin@example.test
    username: admin
    userID: 7f6c2b1e-0d1a-4c55-9a7e-000000000001
    hash: "$admin_hash"
  - email: viewer@example.test
    username: viewer
    userID: 7f6c2b1e-0d1a-4c55-9a7e-000000000002
    hash: "$viewer_hash"
DEX_EOF
  chmod 644 "$STATE/dex.yaml"   # read by the Dex user inside the container; the folder stays 700

  say "stack $ID: network, PostgreSQL, Dex, API"
  docker network create --label "$LABEL=$ID" "$ID" >/dev/null

  POSTGRES_PASSWORD="$pg_pass" POSTGRES_INITDB_ARGS="--locale-provider=icu --icu-locale=und --locale=C.UTF-8" \
  docker run -d --name "$ID-pg" --label "$LABEL=$ID" --network "$ID" \
    -e POSTGRES_PASSWORD -e POSTGRES_DB=pcore -e POSTGRES_INITDB_ARGS \
    --tmpfs /var/lib/postgresql/data:rw postgres:15 \
    -c logging_collector=on -c log_destination=csvlog -c log_directory=log >/dev/null

  docker run -d --name "$ID-dex" --label "$LABEL=$ID" --network "$ID" \
    -p "$host:$dex_port:5556" -v "$STATE/dex.yaml:/etc/dex/config.yaml:ro" \
    -v "$STATE/tls/server.crt:/etc/dex/tls/server.crt:ro" -v "$STATE/tls/server.key:/etc/dex/tls/server.key:ro" \
    ghcr.io/dexidp/dex:v2.41.1 dex serve /etc/dex/config.yaml >/dev/null

  timeout 90 bash -c "until docker exec '$ID-pg' pg_isready -h 127.0.0.1 -U postgres -d pcore -q; do sleep 0.5; done"

  # The SPA (platform-web/dist, built by `npm run build` there) is served by the API with the csp.json policy.
  web=()
  WEB="$(cd "$HERE/../../platform-web" 2>/dev/null && pwd || true)"
  if [ -n "$WEB" ] && [ -f "$WEB/dist/index.html" ]; then
    web=(-v "$WEB:/web:ro" -e PLATFORM_WEB_DIR=/web)
  else
    echo "[dev.sh] note: no platform-web/dist; the API serves its plain home page"
  fi
  PLATFORM_DATABASE_URL="postgresql+asyncpg://postgres:${pg_pass}@${ID}-pg:5432/pcore" \
  PLATFORM_OIDC_ISSUER="$ISSUER" PLATFORM_OIDC_CLIENT_SECRET="$client_secret" PLATFORM_BASE_URL="$API_URL" \
  PCORE_DEV_ADMIN_SUBJECT="$(dex_subject 7f6c2b1e-0d1a-4c55-9a7e-000000000001)" \
  PCORE_DEV_VIEWER_SUBJECT="$(dex_subject 7f6c2b1e-0d1a-4c55-9a7e-000000000002)" \
  PLATFORM_SESSION_IDLE_SECONDS="${PCORE_DEV_SESSION_IDLE_SECONDS:-1800}" \
  PLATFORM_SESSION_ABSOLUTE_SECONDS="${PCORE_DEV_SESSION_ABSOLUTE_SECONDS:-43200}" \
  PLATFORM_ACTOR_TAG_KEY="$(rand 32)" \
  docker create --name "$ID-api" --label "$LABEL=$ID" --network "$ID" --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PIP_NO_CACHE_DIR=1 \
    -e PLATFORM_DATABASE_URL -e PLATFORM_OIDC_ISSUER -e PLATFORM_OIDC_CLIENT_ID=platform-dev \
    -e PLATFORM_OIDC_CLIENT_SECRET -e PLATFORM_BASE_URL -e PLATFORM_OIDC_CA_FILE=/tls/ca.crt \
    -e PLATFORM_TLS_CERT=/tls/server.crt -e PLATFORM_TLS_KEY=/tls/server.key \
    -e PCORE_DEV_ADMIN_SUBJECT -e PCORE_DEV_VIEWER_SUBJECT -e PCORE_DEV_STACK=1 \
    -e PLATFORM_SESSION_IDLE_SECONDS -e PLATFORM_SESSION_ABSOLUTE_SECONDS -e PLATFORM_ACTOR_TAG_KEY \
    "${web[@]}" \
    -p "$host:$api_port:8000" -v "$HERE:/work" -v "$STATE/tls:/tls:ro" -w /work python:3.12-slim bash scripts/dev_api.sh >/dev/null
  # The issuer URL uses the host address, so the browser and the API resolve the same issuer (D0-8). This host's
  # firewall admits traffic to the host address from Docker's default bridge only, not from a private network;
  # so the API also joins the default bridge and routes outbound through it (--gw-priority). The database stays
  # on the private network. `down` removes the container, which ends both attachments.
  docker network connect --gw-priority 1 bridge "$ID-api"
  docker start "$ID-api" >/dev/null

  say "waiting for the API (the first run builds .venv-docker)"
  timeout 300 bash -c "until [ \"\$(curl -s --cacert '$STATE/tls/ca.crt' -o /dev/null -w '%{http_code}' --max-time 3 '$API_URL/health')\" = 200 ]; do
    docker inspect -f '{{.State.Running}}' '$ID-api' 2>/dev/null | grep -q true || exit 1; sleep 1; done" \
    || { docker logs --tail 30 "$ID-api" >&2; false; }

  check
  trap - ERR
  say "up: API $API_URL  issuer $ISSUER  (test users: $STATE/users.txt; CA: $STATE/tls/ca.crt)"
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  check) check ;;
  *) echo "usage: scripts/dev.sh up|check|down" >&2; exit 2 ;;
esac
