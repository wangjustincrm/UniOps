#!/usr/bin/env bash
# D0-7 UI base spike: build the three candidate apps, each as-is and with its
# documented CSP fallback (Base UI CSPProvider, React Aria static pressable
# sheet, Radix react-style-singleton CSSOM alias), run the checks in the Playwright Docker image under
# the production CSP, and write RESULTS.md.
#   ./run.sh            build + check all
#   ./run.sh --no-build check only
#   ./run.sh --no-build baseui   check some candidates (writes results-<ids>.json, no RESULTS.md)
set -euo pipefail
cd "$(dirname "$0")"
SPIKE="$(pwd)"
IMAGE=mcr.microsoft.com/playwright:v1.50.0-noble
NAME=pcore-spike-d07-$$

BUILD=1
if [[ "${1:-}" == "--no-build" ]]; then BUILD=0; shift; fi

for d in baseui aria radix test; do
  [[ -d "$d/node_modules" ]] || (cd "$d" && npm ci --no-audit --no-fund)
done

if [[ $BUILD == 1 ]]; then
  for d in baseui aria radix; do
    echo "== typecheck + build $d"
    (cd "$d" && npx tsc --noEmit -p tsconfig.json && npx vite build --logLevel warn)
  done
  echo "== build the CSP fallback variants"
  (cd baseui && CSP_FALLBACK=1 npx vite build --logLevel warn)   # <CSPProvider disableStyleElements>
  (cd aria && CSP_FALLBACK=1 npx vite build --logLevel warn)     # static react-aria-pressable-style sheet
  (cd radix && RADIX_SHIM=1 npx vite build --logLevel warn)      # react-style-singleton -> CSSOM alias
fi

mkdir -p results
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker run --rm --name "$NAME" --network host \
  --user "$(id -u):$(id -g)" -e HOME=/tmp -e npm_config_cache=/tmp/npm \
  -v "$SPIKE:/work" -w /work/test "$IMAGE" node check.mjs "$@"

if [[ $# -eq 0 ]]; then
  node test/report.mjs
fi
