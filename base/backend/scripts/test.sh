#!/usr/bin/env bash
# The base's tests in a disposable stack: its own Docker network, a PostgreSQL 15 container (tmpfs data) and a Python
# 3.12 container; everything removed on exit. Arguments go to pytest (scripts/test.sh -k uow -x).
# Never reads a host .env and never touches another container or database.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
ID="ubase-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
PG="$ID-pg"; PY="$ID-py"
PGPASS="$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
cleanup() { docker rm -f "$PY" "$PG" >/dev/null 2>&1 || true; docker network rm "$ID" >/dev/null 2>&1 || true; }
trap cleanup EXIT INT TERM
echo "[test.sh] stack $ID"
docker network create "$ID" >/dev/null
export POSTGRES_PASSWORD="$PGPASS"   # by name (-e VAR): the value never appears in argv
docker run -d --name "$PG" --network "$ID" -e POSTGRES_PASSWORD -e POSTGRES_DB=base_test \
  --tmpfs /var/lib/postgresql/data:rw postgres:15 -c fsync=off -c synchronous_commit=off -c full_page_writes=off >/dev/null
timeout 90 bash -c "until docker exec '$PG' pg_isready -h 127.0.0.1 -U postgres -d base_test -q; do sleep 0.5; done"
export BASE_TEST_DATABASE_URL="postgresql+asyncpg://postgres:${PGPASS}@${PG}:5432/base_test"
bash "$HERE/scripts/cjk_font.sh" >/dev/null   # the PDF's CJK font (fetched once into .fonts/)
docker run --rm --name "$PY" --network "$ID" --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PIP_NO_CACHE_DIR=1 -e BASE_TEST_DATABASE_URL -e BASE_TEST_DATA_SCOPE \
  -e PDF_CJK_FONT=/work/.fonts/wqy-zenhei.ttc \
  -v "$HERE:/work" -v "$HERE/../shared:/shared:ro" -w /work python:3.12-slim bash scripts/in_container.sh "$@"
