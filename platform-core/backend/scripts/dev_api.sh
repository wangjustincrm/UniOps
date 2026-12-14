#!/usr/bin/env bash
# Runs inside the dev-stack API container: (re)builds .venv-docker when the pins change (same rule as
# in_container.sh); migrates, seeds, binds the two Dex test users and adds the sample Sales data (all idempotent); then serves
# devstack.app over TLS with uvicorn.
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
PY="$VENV/bin/python"
"$PY" manage.py migrate
"$PY" manage.py seed
"$PY" manage.py create-admin --issuer "$PLATFORM_OIDC_ISSUER" --subject "$PCORE_DEV_ADMIN_SUBJECT" \
  --display-name "Dev Admin" --email admin@example.test --role catalog.admin --role notes.editor \
  --role requests.requester --role requests.approver --role sales.operator
"$PY" manage.py create-admin --issuer "$PLATFORM_OIDC_ISSUER" --subject "$PCORE_DEV_VIEWER_SUBJECT" \
  --display-name "Dev Viewer" --email viewer@example.test --role catalog.viewer --role requests.requester --role sales.viewer
"$PY" -m devstack.sample_sales  # synthetic customers and orders (refused outside the dev stack)
exec "$PY" -m uvicorn --factory devstack.app:create_dev_app --host 0.0.0.0 --port 8000 --no-access-log \
  --ssl-certfile "$PLATFORM_TLS_CERT" --ssl-keyfile "$PLATFORM_TLS_KEY"
