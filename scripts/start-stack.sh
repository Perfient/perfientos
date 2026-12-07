#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"

if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN=python3
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN=python
else
  echo "Error: Python 3 is required to bootstrap .env before starting Docker Compose." >&2
  exit 1
fi

"$PYTHON_BIN" scripts/bootstrap-env.py

if [ "$#" -gt 0 ]; then
  exec docker compose "$@"
fi
exec docker compose up -d --build
