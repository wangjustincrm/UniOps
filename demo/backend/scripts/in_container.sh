#!/usr/bin/env bash
# Inside the disposable container: (re)builds .venv-docker from the base's pins when they change, then runs pytest.
set -euo pipefail
VENV=/work/.venv-docker
WANT="$(cat /base/requirements.txt /base/requirements-dev.txt | sha256sum | cut -d' ' -f1)"
if [ ! -x "$VENV/bin/python" ] || [ "$(cat "$VENV/.pins.sha256" 2>/dev/null)" != "$WANT" ]; then
  echo "[in_container] building $VENV"
  rm -rf "$VENV"; python -m venv "$VENV"
  (cd /base && "$VENV/bin/pip" install -q --no-cache-dir --disable-pip-version-check -r requirements-dev.txt)
  echo "$WANT" > "$VENV/.pins.sha256"
fi
exec "$VENV/bin/python" -m pytest "$@"
