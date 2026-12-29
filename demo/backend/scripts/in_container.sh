#!/usr/bin/env bash
# Inside a disposable container: (re)builds .venv-docker from the base's pins and the demo's when they change, then
#   --serve      creates the tables, seeds the synthetic data (once) and serves the API on :8000
#   anything else: pytest with those arguments
set -euo pipefail
VENV=/work/.venv-docker
WANT="$(cat /base/requirements.txt /base/requirements-provider.txt /base/requirements-dev.txt /work/requirements.txt | sha256sum | cut -d' ' -f1)"
if [ ! -x "$VENV/bin/python" ] || [ "$(cat "$VENV/.pins.sha256" 2>/dev/null)" != "$WANT" ]; then
  echo "[in_container] building $VENV"
  rm -rf "$VENV"; python -m venv "$VENV"
  (cd /base && "$VENV/bin/pip" install -q --no-cache-dir --disable-pip-version-check -r requirements-dev.txt)
  # the demo hosts the identity provider: the base's `provider` extra (also in requirements-dev.txt, named here)
  "$VENV/bin/pip" install -q --no-cache-dir --disable-pip-version-check -r /base/requirements-provider.txt
  "$VENV/bin/pip" install -q --no-cache-dir --disable-pip-version-check -r /work/requirements.txt
  echo "$WANT" > "$VENV/.pins.sha256"
fi
if [ "${1:-}" = "--serve" ]; then
  "$VENV/bin/python" -m demo_app.seed
  # --no-access-log (P1.3): uvicorn's access line would carry /auth/callback?code=&state=; the base's request log
  # records the route only
  exec "$VENV/bin/python" -m uvicorn demo_app.main:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log
fi
exec "$VENV/bin/python" -m pytest "$@"
