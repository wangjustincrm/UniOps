#!/usr/bin/env bash
# PR 4 acceptance in one command: the backend's live OpenAPI export equals the committed document, the generated
# client is up to date with it, CSP hashes current, type checks (with the type
# tests), unit tests, production build; then a disposable dev stack serving the build, the PR 3 browser check and
# the PR 4 browser test, and the stack is removed whatever happens.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$HERE/../platform-core/backend"
cd "$HERE"
LIVE="$(mktemp)"
trap 'rm -f "$LIVE"' EXIT
for pair in "/api/v1 openapi/platform.json" "/svc/platform/v7 openapi/platform.prefix-custom.json"; do
  set -- $pair
  API_PREFIX="$1" scripts/export-openapi.sh "$LIVE" >/dev/null
  cmp -s "$LIVE" "$2" || { diff "$2" "$LIVE" | head -20 >&2 || true
    echo "[acceptance] the backend's live export ($1) differs from $2: run API_PREFIX=$1 scripts/export-openapi.sh $2 and commit" >&2; exit 1; }
  echo "[acceptance] live OpenAPI export ($1) = $2"
done
rm -f "$LIVE"
node scripts/generate-proxy.mjs openapi/platform.json app/gen
git diff --exit-code -- app/gen >/dev/null || { echo "[acceptance] app/gen differs from the document: commit the regenerated files" >&2; exit 1; }
# git diff ignores untracked files: a new <resource>.gen.ts would otherwise pass
[ -z "$(git status --porcelain -- app/gen)" ] || { echo "[acceptance] app/gen has uncommitted or untracked files:" >&2; git status --porcelain -- app/gen >&2; exit 1; }
node scripts/csp-hashes.mjs --check
npx tsc -p tsconfig.json --noEmit
npx tsc -p tsconfig.tests.json --noEmit
npx tsc -p tsconfig.typetests.json --noEmit
npx vitest run
npx vite build
npm run --silent gallery
[ -d e2e/node_modules/playwright-core ] || (cd e2e && npm install --no-audit --no-fund --silent)
trap 'rm -f "$LIVE"; "$BACKEND/scripts/dev.sh" down >/dev/null 2>&1 || true' EXIT
PCORE_DEV_SESSION_IDLE_SECONDS=20 "$BACKEND/scripts/dev.sh" up
"$BACKEND/scripts/dev_browser.sh"
scripts/e2e.sh
echo "[acceptance] ok"
