#!/usr/bin/env bash
# The demo on this machine, to look at in a browser: ./dev.sh up [--dev] [--header] | down | status | sync
#   database  PostgreSQL 15 in a container, data in the docker volume udemo-dev-pgdata (synthetic data only)
#   api       the demo backend in a python:3.12 container, 127.0.0.1:${DEMO_API_PORT:-8799}
#   web       the normal path: a vite build of demo/web served by nginx:alpine (udemo-dev-static, nginx.dev.conf) on
#             :${DEMO_WEB_PORT:-5198}, /api proxied to the api; the build lives in .devstack/web (ignored by git)
#   --dev     instead of the static web: the Vite dev server (udemo-dev-web) on :${DEMO_DEV_PORT:-5199}
#   --header  the dev header instead of the sign-in (see "Who signs in")
#   sync      after a change in base/web: copies it into web/node_modules (npm installs a copy, as with the shell, and
#             does not refresh it), then rebuilds and swaps the new build in at once (static), or restarts Vite (--dev)
#   address   the one of this machine's default route, or DEMO_HOST. A stack with a sign-in never moves to another address
#             by itself: up says so and stops, and DEMO_HOST=<address> decides (see keep_address)
#   down      removes every container of the stack (static and dev web, api, database) and its network
# Synthetic data only; never point it at a real database.
# Network zones (P1.1b §10): PLACEHOLDERS, not the office's ranges — "intranet" is DEMO_NETWORK_ZONES (default
# intranet=10.10.0.0/16) and the trusted proxy is this stack's docker network (nginx, or Vite, sets the browser's
# address in X-Forwarded-For; the api believes it from that network only).
# The page's "Network (demo)" picker fakes the address (X-Demo-Client-IP) or leaves the real one: the api honours it
# with the dev header (and with a sign-in only when DEMO_FAKE_CLIENT_IP=1), and the page shows no picker elsewhere.
# Login-as (P1.1b slice 4) is on here (IDENTITY_IMPERSONATION=1): demo only, off wherever the environment says nothing.
# Who signs in (docs/design/identity-provider.md §12):
#   up        the base's sign-in through UniOps' own provider, which the api hosts at https://<host>:<port>/idp: the
#             page sends you to its sign-in page; the people and their passwords are in .devstack/users.txt (made
#             once, never printed). https with a throw-away CA (.devstack/tls/ca.crt: trust it once in the browser):
#             the __Host- cookies need it. The provider's signing key (.devstack/idp/idp.pem, mode 600) and the
#             demo's client secret (.devstack/oidc.secret) are made once, here, and never leave .devstack.
#   --header  DEV ONLY: the dev header (DEMO_DEV_IDENTITY=1): the page lists the people (GET /api/v1/dev/people) and
#             sends the one picked in X-Demo-User, with no password, over plain http.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="$(cd "$HERE/../base/backend" && pwd)"
STATE="$HERE/.devstack"; mkdir -p "$STATE"
NET=udemo-dev; PG=udemo-dev-pg; API=udemo-dev-api; WEB=udemo-dev-web; STATIC=udemo-dev-static; VOL=udemo-dev-pgdata
DEX=udemo-dev-dex  # a Dex container a stack before 12-17 started: removed by down
TLS="$STATE/tls"; IDP="$STATE/idp"; MODE_FILE="$STATE/mode"   # mode: "header" or "oidc" (sync keeps it)
rand() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }
SHOWN=""; API_PORT="${DEMO_API_PORT:-8799}"; WEB_PORT="${DEMO_WEB_PORT:-5198}"; DEV_PORT="${DEMO_DEV_PORT:-5199}"
# This machine's address: the source address of its default route (`route get` only looks it up, nothing is sent). The
# first of `hostname -I` may be a Docker bridge while networks come and go (12-21), so it is only the fallback.
default_host() {
  local a; a="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") {print $(i + 1); exit}}' || true)"
  if [ -n "$a" ]; then echo "$a"; else hostname -I | awk '{print $1}'; fi
}
HOST="${DEMO_HOST:-$(default_host)}"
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
  local tls=() check="http://127.0.0.1:$DEV_PORT/"
  if [ "$(mode)" = oidc ]; then tls=(-e DEMO_TLS_DIR=/tls -v "$TLS:/tls:ro"); check="https://$HOST:$DEV_PORT/"; fi
  docker run -d --name "$WEB" --network "$NET" --user "$(id -u):$(id -g)" -p "$DEV_PORT:$DEV_PORT" \
    -e HOME=/tmp -e DEMO_API_URL="http://$API:8000" -e DEMO_WEB_PORT="$DEV_PORT" "${tls[@]}" \
    -v "$HERE/web:/web" -w /web node:22-slim node_modules/.bin/vite >/dev/null
  timeout 60 bash -c "until curl -sf --cacert '$TLS/ca.crt' -o /dev/null $check; do sleep 0.5; done" || { docker logs --tail 20 "$WEB"; exit 1; }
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
  # (\r: a checkout with core.autocrlf gives the .conf CRLF endings). The sign-in: the #tls lines, https; the header
  # mode: the #http line, plain http
  local tls=() check="https://$HOST:$WEB_PORT/" keep=tls drop=http
  if [ "$(mode)" = oidc ]; then tls=(-v "$TLS:/tls:ro"); else keep=http; drop=tls; check="http://127.0.0.1:$WEB_PORT/"; fi
  sed -e 's/\r$//' -e "/#$drop /d" -e "s/#$keep //" -e "s/__PORT__/$WEB_PORT/" -e "s/__API__/$API/" "$HERE/nginx.dev.conf" > "$STATE/nginx.conf"
  docker run -d --name "$STATIC" --network "$NET" -p "$WEB_PORT:$WEB_PORT" "${tls[@]}" \
    -v "$STATE/nginx.conf:/etc/nginx/conf.d/default.conf:ro" -v "$DIST:/srv/web:ro" nginx:alpine >/dev/null
  timeout 30 bash -c "until curl -sf --cacert '$TLS/ca.crt' -o /dev/null $check; do sleep 0.5; done" || { docker logs --tail 20 "$STATIC"; exit 1; }
  SHOWN="$WEB_PORT"
}

# Through the web's proxy, the api lists its people (the page's picker): the dev header is what the page will use.
check_people() {
  local url="http://127.0.0.1:$SHOWN/api/v1/dev/people" got
  got="$(curl -sf "$url" | python3 -I -c 'import json, sys; print(len(json.load(sys.stdin)))' || true)"
  [ "${got:-0}" -gt 0 ] || { echo "[dev.sh] $url listed nobody" >&2; docker logs --tail 20 "$API"; exit 1; }
}

# Through the web's https proxy, the sign-in goes to the provider, and the provider asks for the password.
check_sign_in() {
  local url="https://$HOST:$SHOWN" to page
  to="$(curl -s --cacert "$TLS/ca.crt" -o /dev/null -w '%{redirect_url}' "$url/auth/login")"
  case "$to" in "$url/idp/authorize?"*) ;; *) echo "[dev.sh] $url/auth/login did not go to $url/idp (got '${to%%\?*}')" >&2
    docker logs --tail 20 "$API"; exit 1 ;; esac
  page="$(curl -s --cacert "$TLS/ca.crt" -o /dev/null -w '%{redirect_url}' "$to")"
  case "$page" in "$url/idp/login?"*) ;; *) echo "[dev.sh] the provider did not ask for a password (got '${page%%\?*}')" >&2
    docker logs --tail 20 "$API"; exit 1 ;; esac
}

start_web() {
  if [ "${1:-}" = "--dev" ]; then start_dev_web; else build_web; start_static_web; fi
}

mode() {
  cat "$MODE_FILE" 2>/dev/null || echo header
}

# A stack with a sign-in stays at the address its certificate names: another one means a new CA that everybody has to
# trust again, so only DEMO_HOST moves it, never a guess. (Keeping the CA's key to sign a second certificate would be
# worse: whoever reads that file could pass for any site, to every browser that trusts the CA.) Before anything stops.
keep_address() {
  local was up="$*"; [ "$up" != sync ] || up=up  # a move is an up: the api's own address changes too
  [ -z "${DEMO_HOST:-}" ] && [ -f "$TLS/server.crt" ] || return 0
  was="$(openssl x509 -in "$TLS/server.crt" -noout -ext subjectAltName 2>/dev/null | sed -n 's/.*IP Address:\([0-9a-fA-F.:]*\).*/\1/p' || true)"
  [ -n "$was" ] && [ "$was" != "$HOST" ] || return 0
  cat >&2 <<MSG
[dev.sh] this demo is at $was, but this machine's address now looks like $HOST: nothing was stopped or changed.
  keep it at $was:   DEMO_HOST=$was bash $0 $*
  move it to $HOST:   DEMO_HOST=$HOST bash $0 $up   (a new CA: everybody must trust $TLS/ca.crt again)
MSG
  exit 1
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
  chmod 644 "$TLS/server.key" "$TLS/server.crt" "$TLS/ca.crt"   # read by nginx's (and Vite's) own users; the folder is 700
}

# The provider's secrets, once (kept across ups: a new key would end every ID token in flight, new passwords would not
# reach people the seed already gave one): the RSA signing key and the key ring's key-encryption key (mode 600), the
# demo's client secret, the people's
# passwords (`login email password`, the seed's PEOPLE; the seed gives each their own once).
make_idp_secrets() {
  chmod 700 "$STATE"
  (umask 077
   mkdir -p "$IDP"
   [ -f "$IDP/idp.pem" ] || openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$IDP/idp.pem" 2>/dev/null
   chmod 600 "$IDP/idp.pem"
   # the key-encryption key of the provider's key ring (slice 5): 32 random bytes, base64; the keys rotate with it
   [ -f "$IDP/kek" ] || head -c 32 /dev/urandom | base64 > "$IDP/kek"
   chmod 600 "$IDP/kek"
   [ -f "$STATE/oidc.secret" ] || rand 24 > "$STATE/oidc.secret"
   [ -f "$STATE/users.txt" ] || python3 -I - "$HERE/backend/demo_app/seed.py" > "$STATE/users.txt" <<'PY'
import ast, secrets, sys
tree = ast.parse(open(sys.argv[1], encoding="utf-8").read())
people = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
              and any(getattr(t, "id", None) == "PEOPLE" for t in n.targets))
for login in people:
    print(f"{login:<6} {login + '@example.com':<22} {secrets.token_urlsafe(9)}")
PY
   cp "$STATE/users.txt" "$IDP/users.txt")   # the api reads it from the mounted folder (the seed, once per person)
}

# Which web runs now (sync rebuilds that one): --dev when the Vite container is there.
current_mode() {
  docker inspect "$WEB" >/dev/null 2>&1 && echo --dev || echo ""
}

up() {
  local web="" m=oidc
  for a in "$@"; do case "$a" in --dev) web=--dev ;; --header) m=header ;; "") ;;
    *) echo "usage: $0 up [--dev] [--header]" >&2; exit 2 ;; esac; done
  [ "$m" != oidc ] || keep_address up "$@"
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
  echo "$m" > "$MODE_FILE"
  local who=() ready="/api/v1/dev/people"
  if [ "$m" = oidc ]; then
    make_tls
    make_idp_secrets
    # the page's origin (the provider's issuer is it + /idp): the static web's port, or Vite's with --dev
    local web_port="$WEB_PORT"; [ "$web" != "--dev" ] || web_port="$DEV_PORT"
    export DEMO_OIDC_CLIENT_SECRET DEMO_BASE_URL="https://$HOST:$web_port"
    DEMO_OIDC_CLIENT_SECRET="$(cat "$STATE/oidc.secret")"   # by name (-e VAR): the value never appears in argv
    # DEMO_FAKE_CLIENT_IP=1, DEV ONLY: the page's network picker counts with the sign-in too (one browser, both zones)
    # IDENTITY_EMAIL_CODE=1: the e-mailed code after the password (the note's §5.2), into the DEV ONLY outbox
    # (DEMO_DEV_OUTBOX=1: nothing is mailed; the code page links the outbox page, https://<host>/idp/dev-outbox)
    who=(-e DEMO_SIGN_IN=oidc -e DEMO_OIDC_CLIENT_SECRET -e DEMO_BASE_URL -e DEMO_FAKE_CLIENT_IP=1
         -e IDENTITY_EMAIL_CODE=1 -e DEMO_DEV_OUTBOX=1
         -e DEMO_IDP_KEY_FILE=/idp/idp.pem -e DEMO_IDP_KEY_ENCRYPTION_KEY_FILE=/idp/kek
         -e DEMO_PASSWORDS_FILE=/idp/users.txt -v "$IDP:/idp:ro")
    ready="/idp/.well-known/openid-configuration"
  else
    # DEV ONLY: the dev header (no password); X-Demo-Client-IP counts with it (the page's network picker)
    who=(-e DEMO_DEV_IDENTITY=1)
  fi
  bash "$BASE/scripts/cjk_font.sh" >/dev/null   # the PDF's CJK font (fetched once into the base's .fonts/)
  # connections (demo_app/connections.py): the in-memory fake's own host is the only one reached; the partner's
  # secret is a throwaway value made once (by name: never in argv); the carrier's is never set
  [ -f "$STATE/conn.secret" ] || od -An -N12 -tx1 /dev/urandom | tr -d ' \n' > "$STATE/conn.secret"
  export DEMO_SECRET_CONN_PARTNER; DEMO_SECRET_CONN_PARTNER="$(cat "$STATE/conn.secret")"
  docker run -d --name "$API" --network "$NET" --user "$(id -u):$(id -g)" -p "127.0.0.1:$API_PORT:8000" \
    -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PIP_NO_CACHE_DIR=1 -e DEMO_DATABASE_URL "${who[@]}" \
    -e PDF_CJK_FONT=/base/.fonts/wqy-zenhei.ttc \
    -e NETWORK_ZONES -e TRUSTED_PROXIES -e IDENTITY_IMPERSONATION=1 \
    -e DEMO_SFTP_ALLOWED_HOSTS=fake.sftp.invalid -e DEMO_SECRET_CONN_PARTNER \
    -e PYTHONPATH=/base:/work -v "$BASE:/base:ro" -v "$HERE/backend:/work" -w /work \
    python:3.12-slim bash scripts/in_container.sh --serve >/dev/null
  echo "[dev.sh] waiting for the api (the first start builds its venv)"
  timeout 300 bash -c "until curl -sf -o /dev/null http://127.0.0.1:$API_PORT$ready; do sleep 1; done" \
    || { docker logs --tail 40 "$API"; exit 1; }
  sync_base
  start_web "$web"
  if [ "$m" = oidc ]; then
    check_sign_in
    echo "[dev.sh] up: https://$HOST:$SHOWN/ (trust $TLS/ca.crt once; the people and their passwords: $STATE/users.txt)"
  else
    check_people
    echo "[dev.sh] up: http://$HOST:$SHOWN/ (pick a person at the top: dev header, no password)"
  fi
}

status() {
  docker ps --filter "name=udemo-dev" --format '{{.Names}} {{.Status}} {{.Ports}}'
}

case "${1:-}" in
  up) shift; up "$@" ;;
  down) down ;;
  status) status ;;
  sync)
    # it starts a web again (Vite always, the static one when it is gone): at the stack's own address
    if [ "$(mode)" = oidc ] && { [ "$(current_mode)" = "--dev" ] || ! docker inspect "$STATIC" >/dev/null 2>&1; }; then keep_address sync; fi
    sync_base
    if [ "$(current_mode)" = "--dev" ]; then start_dev_web; echo "[dev.sh] base UI synced, Vite restarted"
    else build_web; docker inspect "$STATIC" >/dev/null 2>&1 || start_static_web
      echo "[dev.sh] base UI synced, rebuilt and swapped in"; fi ;;
  *) echo "usage: $0 up [--dev] [--header]|down|status|sync"; exit 2 ;;
esac
