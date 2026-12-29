#!/usr/bin/env bash
# Inside the disposable python:3.12-slim container: (re)builds .venv-docker when the pins change, then runs pytest.
set -euo pipefail
VENV=/work/.venv-docker
WANT="$(cat requirements.txt requirements-provider.txt requirements-dev.txt | sha256sum | cut -d' ' -f1)"
if [ ! -x "$VENV/bin/python" ] || [ "$(cat "$VENV/.pins.sha256" 2>/dev/null)" != "$WANT" ]; then
  echo "[in_container] building $VENV"
  rm -rf "$VENV"; python -m venv "$VENV"
  "$VENV/bin/pip" install -q --no-cache-dir --disable-pip-version-check -r requirements-dev.txt
  echo "$WANT" > "$VENV/.pins.sha256"
fi
exec "$VENV/bin/python" -m pytest "$@"
