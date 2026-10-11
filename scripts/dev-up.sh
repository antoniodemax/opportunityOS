#!/usr/bin/env bash
# Bring up the local stack (P1-T02). Single bring-up form for T04 compose-smoke, T27 and T30.
#
# Proven on Docker 29.1.3 / Compose 2.40.3: `docker compose up -d --wait` exits 0 when the
# one-shot `migrate` service has exited 0, and exits 1 ("service "migrate" didn't complete
# successfully: exit 1") when it fails. So the plain --wait form is used; the documented
# fallback (`up -d --wait db && run --rm migrate && up -d --wait api worker mailpit web`) is
# NOT needed. Evidence: docs/PROGRESS.md, "T02 evidence".
#
# If `up` fails (for example a failed migration), api and worker are stopped so containers
# from an earlier run never keep serving against a schema the migration did not reach.
#
# Usage: scripts/dev-up.sh [extra `docker compose up` args]
#   CI:  COMPOSE_FILE=compose.yaml:compose.ci.yaml scripts/dev-up.sh
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "dev-up: .env not found; creating it from .env.example (local-only placeholder values)" >&2
  cp .env.example .env
fi

docker compose config -q

rc=0
docker compose up -d --wait --build "$@" || rc=$?
if [[ $rc -ne 0 ]]; then
  echo "dev-up: 'docker compose up' failed (exit $rc); stopping api and worker" >&2
  docker compose stop api worker >&2 || true
  exit "$rc"
fi
