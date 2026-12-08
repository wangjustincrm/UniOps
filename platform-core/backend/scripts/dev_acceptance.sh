#!/usr/bin/env bash
# PR 1 acceptance, repeatable: up → check → down, and `down` must leave an unrelated pcore-* container alone.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
SENTINEL="pcore-sentinel-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
trap 'docker rm -f "$SENTINEL" >/dev/null 2>&1 || true' EXIT

docker run -d --name "$SENTINEL" python:3.12-slim sleep 600 >/dev/null
"$HERE/scripts/dev.sh" up
"$HERE/scripts/dev.sh" check
ID="$(sed -n 's/^ID=//p' "$HERE/.devstack/stack.env")"
"$HERE/scripts/dev.sh" down

left="$(docker ps -aq --filter "label=pcore.devstack=$ID" | wc -l)"
nets="$(docker network ls -q --filter "label=pcore.devstack=$ID" | wc -l)"
alive="$(docker inspect -f '{{.State.Running}}' "$SENTINEL")"
[ ! -e "$HERE/.devstack" ] || { echo "FAIL state folder left"; exit 1; }
[ "$left" = 0 ] && [ "$nets" = 0 ] || { echo "FAIL $left containers / $nets networks of $ID left"; exit 1; }
[ "$alive" = true ] || { echo "FAIL down touched the unrelated container $SENTINEL"; exit 1; }
echo "[acceptance] ok: 0 containers and 0 networks of $ID left; unrelated $SENTINEL untouched"
