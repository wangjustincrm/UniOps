#!/usr/bin/env bash
# The demo's tests in a disposable stack (as base/backend/scripts/test.sh): its own Docker network, a PostgreSQL 15
# container (tmpfs data), a Python 3.12 container with the base mounted read-only beside the demo; all removed on exit.
# NETWORK_ZONES: a placeholder (P1.1b §10; the real ranges are the deployment's). IDENTITY_IMPERSONATION=1: Login-as on
# (demo only; off wherever the environment does not say so). Arguments go to pytest.
# Never reads a host .env and never touches another container or database.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
BASE="$(cd "$HERE/../../base/backend" && pwd)"
ID="udemo-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
PG="$ID-pg"; PY="$ID-py"
PGPASS="$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
cleanup() { docker rm -f "$PY" "$PG" >/dev/null 2>&1 || true; docker network rm "$ID" >/dev/null 2>&1 || true; }
trap cleanup EXIT INT TERM
echo "[test.sh] stack $ID"
docker network create "$ID" >/dev/null
export POSTGRES_PASSWORD="$PGPASS"   # by name (-e VAR): the value never appears in argv
docker run -d --name "$PG" --network "$ID" -e POSTGRES_PASSWORD -e POSTGRES_DB=demo_test \
  --tmpfs /var/lib/postgresql/data:rw postgres:15 -c fsync=off -c synchronous_commit=off -c full_page_writes=off >/dev/null
timeout 90 bash -c "until docker exec '$PG' pg_isready -h 127.0.0.1 -U postgres -d demo_test -q; do sleep 0.5; done"
export DEMO_DATABASE_URL="postgresql+asyncpg://postgres:${PGPASS}@${PG}:5432/demo_test"
# connections (demo_app/connections.py): the in-memory fake's own host only, a throwaway partner secret (by name),
# and no scheduler loop (the tests tick it)
export DEMO_SECRET_CONN_PARTNER; DEMO_SECRET_CONN_PARTNER="$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
bash "$BASE/scripts/cjk_font.sh" >/dev/null   # the PDF's CJK font (fetched once into the base's .fonts/)
docker run --rm --name "$PY" --network "$ID" --user "$(id -u):$(id -g)" \
  -e PDF_CJK_FONT=/base/.fonts/wqy-zenhei.ttc \
  -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PIP_NO_CACHE_DIR=1 -e DEMO_DATABASE_URL -e DEMO_DEV_IDENTITY=1 \
  -e NETWORK_ZONES="intranet=10.10.0.0/16" -e IDENTITY_IMPERSONATION=1 \
  -e DEMO_SFTP_ALLOWED_HOSTS=fake.sftp.invalid -e DEMO_SECRET_CONN_PARTNER -e DEMO_CONNECTIONS_LOOP=0 \
  -e PYTHONPATH=/base:/work -v "$BASE:/base:ro" -v "$HERE:/work" -w /work python:3.12-slim bash scripts/in_container.sh "$@"
