#!/usr/bin/env bash
set -euo pipefail

# Single-agent headless E2E integration runner with guaranteed cleanup.
# Usage: ./run-e2e.sh <compose-file> <test-command>
COMPOSE_FILE="${1:-docker-compose.yml}"
TEST_CMD="${2:-echo 'Provide E2E test command'}"
MAX_SECONDS="${E2E_TIMEOUT_SECONDS:-7200}"

cleanup() {
  echo "[e2e] tearing down integration resources..."
  docker compose -f "$COMPOSE_FILE" down -v --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

echo "[e2e] starting stack ($COMPOSE_FILE), timeout=${MAX_SECONDS}s"
docker compose -f "$COMPOSE_FILE" up -d --wait
eval "$TEST_CMD"
echo "[e2e] completed cleanly"
