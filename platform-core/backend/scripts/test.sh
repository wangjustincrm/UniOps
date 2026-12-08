#!/usr/bin/env bash
# One command for the whole M0 suite in a disposable stack:
#   its own Docker network, a PostgreSQL 15 container (tmpfs data) and a Python 3.12 container.
# Everything is removed on exit. Arguments are passed to pytest, e.g. scripts/test.sh -k uow -x
# Never reads the host .env files and never touches another container or database.
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
ID="pcore-m0-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
NET="$ID"
PG="$ID-pg"
PY="$ID-py"
PGPASS="$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"

cleanup() {
  docker rm -f "$PY" "$PG" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

echo "[test.sh] stack $ID"
docker network create "$NET" >/dev/null
export POSTGRES_PASSWORD="$PGPASS"  # passed by name (-e VAR), so the value never appears in argv
# ICU database (DSC: new databases use the ICU provider, root locale) and csvlog (statement evidence for later checks).
export POSTGRES_INITDB_ARGS="--locale-provider=icu --icu-locale=und --locale=C.UTF-8"
docker run -d --name "$PG" --network "$NET" -e POSTGRES_PASSWORD -e POSTGRES_DB=pcore -e POSTGRES_INITDB_ARGS \
  --tmpfs /var/lib/postgresql/data:rw postgres:15 \
  -c fsync=off -c synchronous_commit=off -c full_page_writes=off \
  -c logging_collector=on -c log_destination=csvlog -c log_directory=log >/dev/null

# ready only when the final server accepts TCP (the init server listens on the socket only)
timeout 90 bash -c "until docker exec '$PG' pg_isready -h 127.0.0.1 -U postgres -d pcore -q; do sleep 0.5; done"

export PLATFORM_DATABASE_URL="postgresql+asyncpg://postgres:${PGPASS}@${PG}:5432/pcore"
export PLATFORM_TEST_ADMIN_URL="postgresql+asyncpg://postgres:${PGPASS}@${PG}:5432/postgres"
docker run --rm --name "$PY" --network "$NET" --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e PIP_NO_CACHE_DIR=1 \
  -e PLATFORM_DATABASE_URL -e PLATFORM_TEST_ADMIN_URL \
  -v "$HERE:/work" -w /work python:3.12-slim bash scripts/in_container.sh "$@"
