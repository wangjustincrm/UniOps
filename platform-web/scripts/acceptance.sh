#!/usr/bin/env bash
# PR 4 acceptance in one command: generated client up to date, CSP hashes current, type checks (with the type
# tests), unit tests, production build; then a disposable dev stack serving the build, the PR 3 browser check and
# the PR 4 browser test, and the stack is removed whatever happens.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$HERE/../platform-core/backend"
cd "$HERE"
node scripts/generate-proxy.mjs openapi/platform.json app/gen
git diff --exit-code -- app/gen >/dev/null || { echo "[acceptance] app/gen differs from the document: commit the regenerated files" >&2; exit 1; }
node scripts/csp-hashes.mjs --check
npx tsc -p tsconfig.json --noEmit
npx tsc -p tsconfig.typetests.json --noEmit
npx vitest run
npx vite build
[ -d e2e/node_modules/playwright-core ] || (cd e2e && npm install --no-audit --no-fund --silent)
trap '"$BACKEND/scripts/dev.sh" down >/dev/null 2>&1 || true' EXIT
PCORE_DEV_SESSION_IDLE_SECONDS=20 "$BACKEND/scripts/dev.sh" up
"$BACKEND/scripts/dev_browser.sh"
scripts/e2e.sh
echo "[acceptance] ok"
