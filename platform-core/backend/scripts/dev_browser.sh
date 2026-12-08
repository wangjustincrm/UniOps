#!/usr/bin/env bash
# PR 3a browser check against a running dev stack (scripts/dev.sh up): a real Chromium (Playwright image,
# --network host, so it reaches the same host address as a person's browser) signs in through Dex over HTTPS.
# Then the database is checked: the viewer's refused create left no row and exactly one `denied` audit row; the
# admin's create left one row and exactly one `success` audit row (same transaction as the row).
# The session idle value must be short for the expiry checks: start the stack with PCORE_DEV_SESSION_IDLE_SECONDS.
# Passwords go to the container by name (-e VAR) and are never printed.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
STATE="$HERE/.devstack"
[ -f "$STATE/stack.env" ] || { echo "[dev_browser] no stack (run: scripts/dev.sh up)" >&2; exit 1; }
# shellcheck disable=SC1091
. "$STATE/stack.env"
IMAGE=mcr.microsoft.com/playwright:v1.50.0-noble
IDLE_SECONDS="$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$ID-api" \
  | sed -n 's/^PLATFORM_SESSION_IDLE_SECONDS=//p')"
[ "${IDLE_SECONDS:-0}" -le 60 ] || { echo "[dev_browser] idle is ${IDLE_SECONDS}s; start the stack with PCORE_DEV_SESSION_IDLE_SECONDS<=60" >&2; exit 1; }
ADMIN_PASSWORD="$(awk '$1 == "admin@example.test" {print $2}' "$STATE/users.txt")"
VIEWER_PASSWORD="$(awk '$1 == "viewer@example.test" {print $2}' "$STATE/users.txt")"
export ADMIN_PASSWORD VIEWER_PASSWORD API_URL IDLE_SECONDS

OUT="$(mktemp)"
trap 'rm -f "$OUT"' EXIT
set +e
docker run --rm --name "$ID-browser" --label "pcore.devstack=$ID" --network host --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e npm_config_cache=/tmp/npm -e ADMIN_PASSWORD -e VIEWER_PASSWORD -e API_URL -e IDLE_SECONDS \
  -e CHROME=/ms-playwright/chromium_headless_shell-1155/chrome-linux/headless_shell \
  -v "$HERE/devstack/browser:/b" -w /b "$IMAGE" \
  bash -c '[ -d node_modules/playwright-core ] || npm i --silent --no-audit --no-fund --no-save playwright-core@1.50.0
           node sign_in.mjs' | tee "$OUT"
status=${PIPESTATUS[0]}
set -e

writes="$(sed -n 's/^{"writes":\(.*\)}$/\1/p' "$OUT")"
val() { python3 -I -c 'import json,sys; w=json.loads(sys.argv[1]); print(w[sys.argv[2]][sys.argv[3]])' "$writes" "$1" "$2"; }
psql() { docker exec "$ID-pg" psql -U postgres -d pcore -tAc "$1"; }
q() { psql "SELECT count(*) FROM catalog.catalog_category WHERE code = '$1'"; }
audit() { psql "SELECT coalesce(string_agg(result, ','), '-') FROM platform.audit_log WHERE correlation_id = '$1'"; }
v_code="$(val refused code)"; v_cid="$(val refused cid)"; a_code="$(val stored code)"; a_cid="$(val stored cid)"
v_rows="$(q "$v_code")"; v_audit="$(audit "$v_cid")"; a_rows="$(q "$a_code")"; a_audit="$(audit "$a_cid")"
events="$(psql "SELECT string_agg(kind || '=' || n, ' ' ORDER BY kind) FROM (SELECT kind, count(*) n FROM platform.security_event GROUP BY kind) k")"
echo "[dev_browser] database: viewer create: $v_rows row(s), audit [$v_audit]; admin create: $a_rows row(s), audit [$a_audit]; security events: $events"
if [ "$v_rows" != 0 ] || [ "$v_audit" != denied ]; then
  echo "[dev_browser] FAIL refused write: want 0 rows and exactly one audit row (denied)"; status=1
fi
if [ "$a_rows" != 1 ] || [ "$a_audit" != success ]; then
  echo "[dev_browser] FAIL allowed write: want 1 row and exactly one audit row (success)"; status=1
fi
[ "$status" = 0 ] && echo "[dev_browser] ok" || echo "[dev_browser] FAIL"
exit "$status"
