#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -d ".venv" ]; then
  echo "Virtual environment not found. Run ./scripts/bootstrap_local.sh first."
  exit 1
fi

source .venv/bin/activate

HOST="$(grep '^APP_HOST=' .env | cut -d '=' -f 2-)"
PORT="$(grep '^APP_PORT=' .env | cut -d '=' -f 2-)"
RELOAD="$(grep '^APP_RELOAD=' .env | cut -d '=' -f 2- || true)"

UVICORN_ARGS=(
  app.main:app
  --host "${HOST:-127.0.0.1}"
  --port "${PORT:-8000}"
)

if [ "${RELOAD:-false}" = "true" ]; then
  UVICORN_ARGS+=(--reload)
fi

exec uvicorn "${UVICORN_ARGS[@]}"
