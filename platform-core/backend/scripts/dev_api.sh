#!/usr/bin/env bash
# Runs inside the dev-stack API container: (re)builds .venv-docker when the pins change (same rule as
# in_container.sh), then serves devstack.app with uvicorn.
set -euo pipefail
VENV=/work/.venv-docker
REQ=requirements.lock
WANT="$(sha256sum "$REQ" | cut -d' ' -f1)"
if [ ! -x "$VENV/bin/python" ] || [ "$(cat "$VENV/.pins.sha256" 2>/dev/null)" != "$WANT" ]; then
  echo "[dev_api] building $VENV from $REQ"
  rm -rf "$VENV"
  python -m venv "$VENV"
  "$VENV/bin/pip" install -q --no-cache-dir --disable-pip-version-check -r "$REQ"
  echo "$WANT" > "$VENV/.pins.sha256"
fi
exec "$VENV/bin/python" -m uvicorn --factory devstack.app:create_dev_app --host 0.0.0.0 --port 8000 --no-access-log
