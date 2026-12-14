#!/usr/bin/env bash
# The browser tests (pr4.mjs, placements.mjs, requests.mjs, customers.mjs) against a running dev stack (platform-core/backend/scripts/dev.sh up, started AFTER
# `npm run build` so the API serves dist/). Chromium, Firefox and WebKit from the Playwright image, --network host.
# Then the database is checked through the stack's PostgreSQL container. Passwords go by name (-e VAR), never printed.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$HERE/../platform-core/backend"
STATE="$BACKEND/.devstack"
[ -f "$STATE/stack.env" ] || { echo "[e2e] no stack (run: platform-core/backend/scripts/dev.sh up)" >&2; exit 1; }
# shellcheck disable=SC1091
. "$STATE/stack.env"
IMAGE=mcr.microsoft.com/playwright:v1.50.0-noble
ADMIN_PASSWORD="$(awk '$1 == "admin@example.test" {print $2}' "$STATE/users.txt")"
VIEWER_PASSWORD="$(awk '$1 == "viewer@example.test" {print $2}' "$STATE/users.txt")"
export ADMIN_PASSWORD VIEWER_PASSWORD API_URL

OUT="$(mktemp)"
trap 'rm -f "$OUT"' EXIT
set +e
docker run --rm --name "$ID-e2e" --label "pcore.devstack=$ID" --network host --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e npm_config_cache=/tmp/npm -e ADMIN_PASSWORD -e VIEWER_PASSWORD -e API_URL \
  -v "$HERE:/w:ro" -v "$HERE/e2e/node_modules:/w/e2e/node_modules" -w /w/e2e "$IMAGE" \
  bash -c 'node pr4.mjs; a=$?; node placements.mjs; b=$?; node requests.mjs; c=$?; node customers.mjs; d=$?; exit $((a || b || c || d))' | tee "$OUT"
status=${PIPESTATUS[0]}
set -e

writes="$(sed -n 's/^{"writes":\(.*\)}$/\1/p' "$OUT")"
val() { python3 -I -c 'import json,sys; w=json.loads(sys.argv[1]); print(w[sys.argv[2]][sys.argv[3]])' "$writes" "$1" "$2"; }
psql() { docker exec "$ID-pg" psql -U postgres -d pcore -tAc "$1"; }
if [ -n "$writes" ] && [ "$writes" != "{}" ]; then
  id="$(val created id)"; code="$(val created code)"; cid="$(val refused cid)"
  [[ "$id" =~ ^[0-9a-f-]{36}$ ]] || { echo "[e2e] bad id" >&2; exit 1; }
  row="$(psql "SELECT code || '|' || version FROM catalog.catalog_category WHERE id = '$id'")"
  audit="$(psql "SELECT string_agg(action || ':' || result, ',' ORDER BY id) FROM platform.audit_log WHERE ref_id = '$id'")"
  refused_rows="$(psql "SELECT count(*) FROM platform.audit_log WHERE correlation_id = '${cid//[^A-Za-z0-9_-]/}' AND result = 'denied'")"
  echo "[e2e] database: row $row; audit $audit; viewer's direct create: $refused_rows denied row(s)"
  if [ "${row%%|*}" != "$code" ] || [ "$refused_rows" != "1" ] || [[ "$audit" != catalog.category.create:success,catalog.category.update:success* ]]; then
    echo "[e2e] database check FAILED" >&2; status=1
  fi
else
  echo "[e2e] no writes reported" >&2; status=1
fi
revealed="$(sed -n 's/^{"revealed":{"id":"\([0-9a-f-]\{36\}\)"}}$/\1/p' "$OUT")"
if [ -n "$revealed" ]; then
  reveal_audit="$(psql "SELECT string_agg(result || ':' || safe_meta::text, ',') FROM platform.audit_log WHERE action = 'sales.customer.reveal' AND ref_id = '$revealed'")"
  echo "[e2e] database: reveal audit $reveal_audit"
  [ "$reveal_audit" = 'success:{"field": "email"}' ] || { echo "[e2e] reveal audit check FAILED" >&2; status=1; }
else
  echo "[e2e] no reveal reported" >&2; status=1
fi
[ "$status" = 0 ] && echo "[e2e] ok" || echo "[e2e] FAILED" >&2
exit "$status"
