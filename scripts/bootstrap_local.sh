#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required but not found. Install uv first: https://docs.astral.sh/uv/"
  exit 1
fi

if [ ! -f ".env" ]; then
  cp .env.example .env
fi

uv sync

echo
echo "Local environment is ready."
echo "Activate it with: source .venv/bin/activate"
echo "Start the app with: ./scripts/start_local.sh"
