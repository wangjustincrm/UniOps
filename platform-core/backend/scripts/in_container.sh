#!/usr/bin/env bash
# Runs inside the disposable python:3.12-slim container: (re)builds .venv-docker when the pins change,
# then runs pytest. The venv lives in the mounted backend directory (git-ignored).
set -euo pipefail
VENV=/work/.venv-docker
REQ=requirements.lock
[ -f "$REQ" ] || REQ=requirements.txt
WANT="$(sha256sum "$REQ" | cut -d' ' -f1)"
if [ ! -x "$VENV/bin/python" ] || [ "$(cat "$VENV/.pins.sha256" 2>/dev/null)" != "$WANT" ]; then
  echo "[in_container] building $VENV from $REQ"
  rm -rf "$VENV"
  python -m venv "$VENV"
  "$VENV/bin/pip" install -q --no-cache-dir --disable-pip-version-check -r "$REQ"
  echo "$WANT" > "$VENV/.pins.sha256"
fi
"$VENV/bin/python" --version
exec "$VENV/bin/python" -m pytest "$@"
