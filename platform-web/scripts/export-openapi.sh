#!/usr/bin/env bash
# Exports the backend's OpenAPI document (no database) into openapi/platform.json: the one input of the generator.
# With an argument, writes there instead (acceptance.sh compares the live export with the committed document).
# API_PREFIX=/svc/… exports with that `AppSettings.api_prefix` (openapi/platform.prefix-custom.json: the tests
# generate a client from it to prove the prefix comes from the backend).
# Runs `manage.py export-openapi` in a disposable python:3.12-slim container (never the host Python, never a host .env).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$HERE/../platform-core/backend"
[ -L "$BACKEND/.venv-docker/bin/python" ] || { echo "[export-openapi] run platform-core/backend/scripts/test.sh once to build .venv-docker" >&2; exit 1; }
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$BACKEND:/work" -w /work python:3.12-slim .venv-docker/bin/python manage.py export-openapi --api-prefix "${API_PREFIX:-/api/v1}" \
  > "$HERE/openapi/platform.json.tmp"
OUT="${1:-$HERE/openapi/platform.json}"
mv "$HERE/openapi/platform.json.tmp" "$OUT"
echo "[export-openapi] $OUT ($(wc -c < "$OUT") bytes)"
