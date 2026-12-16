#!/usr/bin/env bash
# The demo on this machine, to look at in a browser: ./dev.sh up [--dev] | down | status | sync
#   database  PostgreSQL 15 in a container, data in the docker volume udemo-dev-pgdata (synthetic data only)
#   api       the demo backend in a python:3.12 container, 127.0.0.1:${DEMO_API_PORT:-8799}
#   web       the normal path: a vite build of demo/web served by nginx:alpine (udemo-dev-static, nginx.dev.conf) on
#             :${DEMO_WEB_PORT:-5198}, /api proxied to the api; the build lives in .devstack/web (ignored by git)
#   --dev     instead of the static web: the Vite dev server (udemo-dev-web) on :${DEMO_DEV_PORT:-5199}
#   sync      after a change in base/web: copies it into web/node_modules (npm installs a copy, as with the shell, and
#             does not refresh it), then rebuilds and swaps the new build in at once (static), or restarts Vite (--dev)
#   down      removes every container of the stack (static and dev web, api, database) and its network
# Phase 0: no login (a person is picked in the page). Synthetic data only; never point it at a real database.
# Network zones (P1.1b §10): PLACEHOLDERS, not the office's ranges — "intranet" is DEMO_NETWORK_ZONES (default
# intranet=10.10.0.0/16) and the trusted proxy is this stack's docker network (nginx, or Vite, sets the browser's
# address in X-Forwarded-For; the api believes it from that network only).
# The page's "Network (demo)" picker fakes the address (X-Demo-Client-IP) or leaves the real one.
# Login-as (P1.1b slice 4) is on here (IDENTITY_IMPERSONATION=1): demo only, off wherever the environment says nothing.
# Sign-in through Dex (P1.3 slice 2): `DEMO_SIGN_IN=oidc ./dev.sh up`. Opt-in until the page signs in (slice 3): the
#   page still sends X-Demo-User, which the api in this mode refuses. In this mode:
#   - a throw-away CA and a server certificate for the host address (.devstack/tls; ca.crt is the one to trust), valid
#     90 days, made again when it is near the end or the address changes;
#   - the web (nginx) serves https on :$WEB_PORT and proxies /auth/ to the api; Dex serves https on
#     :${DEMO_DEX_PORT:-5197} at https://<host>:<port>/dex, with every seeded person as a static user (demo_app/dex.py);
#   - the passwords are made once into .devstack/users.txt and the client secret into .devstack/oidc.secret (mode 600,
#     never printed); the seed binds each person to their Dex subject;
#   - the api joins Docker's default bridge as its gateway too: this host's firewall lets a container reach the host
#     address (the issuer, the same URL the browser uses) from the default bridge only (platform-core's dev.sh).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="$(cd "$HERE/../base/backend" && pwd)"
STATE="$HERE/.devstack"; mkdir -p "$STATE"
NET=udemo-dev; PG=udemo-dev-pg; API=udemo-dev-api; WEB=udemo-dev-web; STATIC=udemo-dev-static; VOL=udemo-dev-pgdata
DEX=udemo-dev-dex
SHOWN=""; API_PORT="${DEMO_API_PORT:-8799}"; WEB_PORT="${DEMO_WEB_PORT:-5198}"; DEV_PORT="${DEMO_DEV_PORT:-5199}"
SIGN_IN="${DEMO_SIGN_IN:-dev}"; HOST="${DEMO_HOST:-$(hostname -I | awk '{print $1}')}"; DEX_PORT="${DEMO_DEX_PORT:-5197}"
ISSUER="https://$HOST:$DEX_PORT/dex"; CLIENT_ID=udemo; TLS="$STATE/tls"
rand() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }
DIST="$STATE/web"  # builds: dist-<time>/, and `current` -> the one served

stop_web() {
  docker rm -f "$WEB" "$STATIC" >/dev/null 2>&1 || true
}

on_network() {
  docker network inspect "$NET" -f '{{range .Containers}}{{.Name}} {{end}}' 2>/dev/null || true
}

down() {
  stop_web
  docker rm -f "$API" "$DEX" "$PG" >/dev/null 2>&1 || true
  if docker network inspect "$NET" >/dev/null 2>&1 && ! docker network rm "$NET" >/dev/null 2>&1; then
    # not ours to remove: say whose they are instead of failing later with "network already exists"
    echo "[dev.sh] network $NET is still used by: $(on_network)— stop those first" >&2
    return 1
  fi
  echo "[dev.sh] down (data kept in volume $VOL; 'docker volume rm $VOL' to forget it)"
}

sync_base() {
  rsync -a --delete "$HERE/../base/web/src/platform-ui/" "$HERE/web/node_modules/@uniops/base-ui/src/platform-ui/"
  cp "$HERE/../base/web/package.json" "$HERE/web/node_modules/@uniops/base-ui/package.json"
}

# The Vite dev server (up --dev): live source, hot reload.
start_dev_web() {
  stop_web
  # Vite's dep cache keeps the old browserHash (?v=), so browsers keep the old base-ui modules (cached immutable): a
  # synced base-ui then fails with "does not provide an export named ..." (12-16). A fresh cache = a new hash.
  rm -rf "$HERE/web/node_modules/.vite"
  # In a container like the api: a port Docker publishes is reachable from the office network (the host's firewall
  # stops a port a host process opens). node:22-slim = the host's Node and glibc, so node_modules' native parts load.
  docker run -d --name "$WEB" --network "$NET" --user "$(id -u):$(id -g)" -p "$DEV_PORT:$DEV_PORT" \
    -e HOME=/tmp -e DEMO_API_URL="http://$API:8000" -e DEMO_WEB_PORT="$DEV_PORT" \
    -v "$HERE/web:/web" -w /web node:22-slim node_modules/.bin/vite >/dev/null
  timeout 60 bash -c "until curl -sf -o /dev/null http://127.0.0.1:$DEV_PORT/; do sleep 0.5; done" || { docker logs --tail 20 "$WEB"; exit 1; }
  SHOWN="$DEV_PORT"
}

# A vite build of demo/web in a throwaway container, into a new dist dir; then `current` points at it in one step
# (a rename of a symlink: nginx serves either the old build or the new one, never half of one). Older builds go.
build_web() {
  mkdir -p "$DIST"
  local name; name="dist-$(date +%Y%m%d-%H%M%S)"
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$HERE/web:/web" -v "$DIST:/out" -w /web node:22-slim \
    node_modules/.bin/vite build --outDir "/out/$name" --emptyOutDir --logLevel warn
  [ -f "$DIST/$name/index.html" ] || { echo "[dev.sh] the build wrote no index.html" >&2; exit 1; }
  ln -sfn "$name" "$DIST/current.tmp" && mv -T "$DIST/current.tmp" "$DIST/current"
  find "$DIST" -mindepth 1 -maxdepth 1 -type d -name 'dist-*' ! -name "$name" -exec rm -rf {} +
}

# The normal web (up): nginx:alpine serving the build, /api proxied to the api (nginx.dev.conf).
start_static_web() {
  stop_web
  # (\r: a checkout with core.autocrlf gives the .conf CRLF endings)
  local listen="$WEB_PORT" tls="" mount=() url="http://127.0.0.1:$WEB_PORT" curl_tls=()
  if [ "$SIGN_IN" = oidc ]; then
    listen="$WEB_PORT ssl"; mount=(-v "$TLS:/tls:ro"); url="https://$HOST:$WEB_PORT"; curl_tls=(--cacert "$TLS/ca.crt")
    tls="ssl_certificate /tls/server.crt; ssl_certificate_key /tls/server.key;"
  fi
  sed -e 's/\r$//' -e "s/__LISTEN__/$listen/" -e "s|#__TLS__|$tls|" -e "s/__API__/$API/" "$HERE/nginx.dev.conf" \
    > "$STATE/nginx.conf"
  docker run -d --name "$STATIC" --network "$NET" -p "$WEB_PORT:$WEB_PORT" "${mount[@]}" \
    -v "$STATE/nginx.conf:/etc/nginx/conf.d/default.conf:ro" -v "$DIST:/srv/web:ro" nginx:alpine >/dev/null
  timeout 30 bash -c "until curl -sf ${curl_tls[*]} -o /dev/null $url/; do sleep 0.5; done" || { docker logs --tail 20 "$STATIC"; exit 1; }
  if [ "$SIGN_IN" = oidc ]; then
    # through the proxy, the api starts a sign-in: a redirect to the issuer (so it read the discovery from Dex). The
    # browser's address behind nginx is the api's test (tests/test_sign_in.py), as there is no header to name a person.
    local to
    to="$(curl -s "${curl_tls[@]}" -o /dev/null -w '%{redirect_url}' "$url/auth/login")"
    case "$to" in "$ISSUER/auth?"*) ;; *) echo "[dev.sh] /auth/login did not go to $ISSUER (got '${to%%\?*}')" >&2
      docker logs --tail 20 "$API"; exit 1 ;; esac
    SHOWN="$WEB_PORT"; return
  fi
  # through the proxy too (one origin), and the api must see the browser's address, not nginx's: X-Forwarded-For is
  # believed from this network (TRUSTED_PROXIES); if it is not, every request would count from nginx's address
  local seen nginx_ip
  seen="$(curl -sf -H 'X-Demo-User: ray' "http://127.0.0.1:$WEB_PORT/api/v1/me" \
    | python3 -c 'import json, sys; print((json.load(sys.stdin).get("network") or {}).get("ip") or "")')" \
    || { docker logs --tail 20 "$STATIC"; exit 1; }
  nginx_ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$STATIC")"
  [ "$seen" != "$nginx_ip" ] || { echo "[dev.sh] the api sees nginx ($nginx_ip), not the browser: check TRUSTED_PROXIES" >&2; exit 1; }
  SHOWN="$WEB_PORT"
}

start_web() {
  if [ "${1:-}" = "--dev" ]; then start_dev_web; else build_web; start_static_web; fi
}

# Which web runs now (sync rebuilds that one): --dev when the Vite container is there.
current_mode() {
  docker inspect "$WEB" >/dev/null 2>&1 && echo --dev || echo ""
}

# A CA and a server certificate for the host address (platform-core's make_tls): kept while valid for a week more and
# for this address; else made again (the CA key is deleted once it has signed: nothing more is ever signed).
make_tls() {
  if [ -f "$TLS/server.crt" ] && openssl x509 -in "$TLS/server.crt" -noout -checkend 604800 >/dev/null 2>&1 \
     && openssl x509 -in "$TLS/server.crt" -noout -ext subjectAltName 2>/dev/null | grep -q "IP Address:$HOST\$"; then
    return
  fi
  rm -rf "$TLS"; mkdir -m 700 -p "$TLS"
  openssl req -x509 -newkey rsa:2048 -nodes -days 90 -keyout "$TLS/ca.key" -out "$TLS/ca.crt" \
    -subj "/CN=udemo dev CA $(rand 3)" -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -keyout "$TLS/server.key" -out "$TLS/server.csr" -subj "/CN=$HOST" 2>/dev/null
  printf 'subjectAltName=IP:%s\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n' \
    "$HOST" > "$TLS/server.ext"
  openssl x509 -req -in "$TLS/server.csr" -CA "$TLS/ca.crt" -CAkey "$TLS/ca.key" -CAcreateserial -days 90 \
    -extfile "$TLS/server.ext" -out "$TLS/server.crt" 2>/dev/null
  rm -f "$TLS/server.csr" "$TLS/server.ext" "$TLS/ca.srl" "$TLS/ca.key"
  chmod 644 "$TLS/server.key" "$TLS/server.crt" "$TLS/ca.crt"   # read by Dex's and nginx's own users; the folder is 700
}

# Dex with every seeded person (demo_app/dex.py users): passwords made once (users.txt), hashed for Dex at each start.
start_dex() {
  chmod 700 "$STATE"   # the client secret and the passwords live here (the files Dex and nginx read are mounted)
  make_tls
  local people; people="$(python3 -I "$HERE/backend/demo_app/dex.py" users)"
  (umask 077
   [ -f "$STATE/oidc.secret" ] || rand 16 > "$STATE/oidc.secret"
   [ -f "$STATE/users.txt" ] || while IFS=$'\t' read -r login email _; do
     printf '%-6s %-22s %s\n' "$login" "$email" "$(rand 9)"; done <<<"$people" > "$STATE/users.txt")
  local hashes
  hashes="$(docker run --rm -i python:3.12-slim python -W ignore -c '
import crypt, sys
for line in sys.stdin:
    login, email, password = line.split()
    print(login, crypt.crypt(password, crypt.mksalt(crypt.METHOD_BLOWFISH, rounds=1 << 10)))' < "$STATE/users.txt")"
  local secret; secret="$(cat "$STATE/oidc.secret")"
  (umask 077; {
    printf 'issuer: %s\nstorage:\n  type: memory\nweb:\n  https: 0.0.0.0:5556\n' "$ISSUER"
    printf '  tlsCert: /etc/dex/tls/server.crt\n  tlsKey: /etc/dex/tls/server.key\n'
    printf 'oauth2:\n  skipApprovalScreen: true\nenablePasswordDB: true\nstaticClients:\n'
    printf '  - id: %s\n    name: UniOps base demo\n    secret: %s\n    redirectURIs:\n      - https://%s:%s/auth/callback\n' \
      "$CLIENT_ID" "$secret" "$HOST" "$WEB_PORT"
    printf 'staticPasswords:\n'
    while IFS=$'\t' read -r login email uid; do
      printf '  - email: %s\n    username: %s\n    userID: %s\n    hash: "%s"\n' \
        "$email" "$login" "$uid" "$(awk -v l="$login" '$1 == l {print $2}' <<<"$hashes")"
    done <<<"$people"
  } > "$STATE/dex.yaml")
  chmod 644 "$STATE/dex.yaml"   # read by the Dex user in the container; .devstack stays the owner's
  docker run -d --name "$DEX" --network "$NET" -p "$HOST:$DEX_PORT:5556" -v "$STATE/dex.yaml:/etc/dex/config.yaml:ro" \
    -v "$TLS/server.crt:/etc/dex/tls/server.crt:ro" -v "$TLS/server.key:/etc/dex/tls/server.key:ro" \
    ghcr.io/dexidp/dex:v2.41.1 dex serve /etc/dex/config.yaml >/dev/null
  local got
  got="$(timeout 30 bash -c "until curl -sf --cacert '$TLS/ca.crt' '$ISSUER/.well-known/openid-configuration'; do sleep 0.5; done" \
         | python3 -I -c 'import json, sys; print(json.load(sys.stdin).get("issuer", ""))' || true)"
  [ "$got" = "$ISSUER" ] || { echo "[dev.sh] Dex's discovery names '$got', not $ISSUER" >&2; docker logs --tail 20 "$DEX"; exit 1; }
}

up() {
  down >/dev/null
  if docker network inspect "$NET" >/dev/null 2>&1; then
    echo "[dev.sh] network $NET exists and is used by: $(on_network)— stop those first" >&2; exit 1
  fi
  [ -f "$STATE/pg.pass" ] || od -An -N12 -tx1 /dev/urandom | tr -d ' \n' > "$STATE/pg.pass"
  export POSTGRES_PASSWORD; POSTGRES_PASSWORD="$(cat "$STATE/pg.pass")"
  docker network create "$NET" >/dev/null
  # DEV ONLY: placeholder zone, and the whole docker network trusted as proxies (nginx, or Vite with --dev, sets the
  # browser's address in X-Forwarded-For).
  # Never copy this to production: there TRUSTED_PROXIES names the edge proxy alone, and trusting a whole subnet lets
  # any container on it claim any client address.
  export NETWORK_ZONES="${DEMO_NETWORK_ZONES:-intranet=10.10.0.0/16}" TRUSTED_PROXIES
  TRUSTED_PROXIES="$(docker network inspect "$NET" -f '{{range .IPAM.Config}}{{.Subnet}},{{end}}')"
  docker run -d --name "$PG" --network "$NET" -e POSTGRES_PASSWORD -e POSTGRES_DB=base_demo \
    -v "$VOL:/var/lib/postgresql/data" postgres:15 >/dev/null
  timeout 90 bash -c "until docker exec '$PG' pg_isready -h 127.0.0.1 -U postgres -d base_demo -q; do sleep 0.5; done"
  export DEMO_DATABASE_URL="postgresql+asyncpg://postgres:${POSTGRES_PASSWORD}@${PG}:5432/base_demo"
  local sign_in=(-e DEMO_DEV_IDENTITY=1)
  if [ "$SIGN_IN" = oidc ]; then
    start_dex
    export DEMO_SIGN_IN=oidc DEMO_OIDC_ISSUER="$ISSUER" DEMO_OIDC_CLIENT_ID="$CLIENT_ID" DEMO_OIDC_CLIENT_SECRET
    export DEMO_BASE_URL="https://$HOST:$WEB_PORT"
    DEMO_OIDC_CLIENT_SECRET="$(cat "$STATE/oidc.secret")"   # by name (-e VAR): the value never appears in argv
    sign_in=(-e DEMO_SIGN_IN -e DEMO_OIDC_ISSUER -e DEMO_OIDC_CLIENT_ID -e DEMO_OIDC_CLIENT_SECRET -e DEMO_BASE_URL
             -e DEMO_OIDC_CA_FILE=/tls/ca.crt -v "$TLS:/tls:ro")
  elif [ "$SIGN_IN" != dev ]; then
    echo "[dev.sh] DEMO_SIGN_IN is oidc or nothing (got '$SIGN_IN')" >&2; exit 2
  fi
  docker create --name "$API" --network "$NET" --user "$(id -u):$(id -g)" -p "127.0.0.1:$API_PORT:8000" \
    -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PIP_NO_CACHE_DIR=1 -e DEMO_DATABASE_URL "${sign_in[@]}" \
    -e NETWORK_ZONES -e TRUSTED_PROXIES -e IDENTITY_IMPERSONATION=1 \
    -e PYTHONPATH=/base:/work -v "$BASE:/base:ro" -v "$HERE/backend:/work" -w /work \
    python:3.12-slim bash scripts/in_container.sh --serve >/dev/null
  # the issuer is the host's address (the browser's URL): reached through the default bridge (see the top)
  [ "$SIGN_IN" != oidc ] || docker network connect --gw-priority 1 bridge "$API"
  docker start "$API" >/dev/null
  echo "[dev.sh] waiting for the api (the first start builds its venv)"
  if [ "$SIGN_IN" = oidc ]; then
    timeout 300 bash -c "until [ \"\$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$API_PORT/auth/login)\" = 302 ]; do sleep 1; done" \
      || { docker logs --tail 40 "$API"; exit 1; }
  else
    timeout 300 bash -c "until curl -sf -o /dev/null -H 'X-Demo-User: ray' http://127.0.0.1:$API_PORT/api/v1/me; do sleep 1; done" \
      || { docker logs --tail 40 "$API"; exit 1; }
  fi
  sync_base
  start_web "${1:-}"
  if [ "$SIGN_IN" = oidc ]; then
    echo "[dev.sh] up: https://$HOST:$SHOWN/ (sign in at /auth/login; trust $TLS/ca.crt; people: $STATE/users.txt)"
  else
    echo "[dev.sh] up: http://$HOST:$SHOWN/"
  fi
}

status() {
  docker ps --filter "name=udemo-dev" --format '{{.Names}} {{.Status}} {{.Ports}}'
}

case "${1:-}" in
  up) up "${2:-}" ;;
  down) down ;;
  status) status ;;
  sync)
    sync_base
    if [ "$(current_mode)" = "--dev" ]; then start_dev_web; echo "[dev.sh] base UI synced, Vite restarted"
    else build_web; docker inspect "$STATIC" >/dev/null 2>&1 || start_static_web
      echo "[dev.sh] base UI synced, rebuilt and swapped in"; fi ;;
  *) echo "usage: $0 up [--dev]|down|status|sync"; exit 2 ;;
esac
