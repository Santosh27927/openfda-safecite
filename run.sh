#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT_DIR/.venv"
BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  trap - INT TERM EXIT
  [[ -z "$FRONTEND_PID" ]] || kill "$FRONTEND_PID" 2>/dev/null || true
  [[ -z "$BACKEND_PID" ]] || kill "$BACKEND_PID" 2>/dev/null || true
  [[ -z "$FRONTEND_PID" ]] || wait "$FRONTEND_PID" 2>/dev/null || true
  [[ -z "$BACKEND_PID" ]] || wait "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

if [[ ! -f "$ROOT_DIR/.env" ]]; then
  echo "Missing .env. Copy .env.example to .env. Fireworks credentials are optional for direct FDA lookup." >&2
  exit 1
fi

find_python() {
  for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}

if [[ ! -x "$VENV/bin/python" ]] || ! "$VENV/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
  PYTHON_BIN="${PYTHON_BIN:-$(find_python || true)}"
  if [[ -z "$PYTHON_BIN" ]]; then
    echo "Python 3.11+ is required. Install Python 3.12 or run with Docker: docker compose up --build -d" >&2
    exit 1
  fi
  if [[ -d "$VENV" ]]; then
    echo "Recreating .venv because Python 3.11+ is required by current dependencies." >&2
    rm -rf "$VENV"
  fi
  "$PYTHON_BIN" -m venv "$VENV"
fi
REQUIREMENTS_HASH="$(shasum -a 256 "$ROOT_DIR/backend/requirements.txt" "$ROOT_DIR/backend/requirements-dev.txt" | shasum -a 256 | awk '{print $1}')"
if [[ ! -f "$VENV/.requirements-hash" ]] || [[ "$(cat "$VENV/.requirements-hash")" != "$REQUIREMENTS_HASH" ]]; then
  "$VENV/bin/python" -m pip install -r "$ROOT_DIR/backend/requirements-dev.txt"
  echo "$REQUIREMENTS_HASH" > "$VENV/.requirements-hash"
fi

read -r ENV_BACKEND_PORT ENV_FRONTEND_PORT < <(ROOT_DIR="$ROOT_DIR" "$VENV/bin/python" -c 'import os; from dotenv import dotenv_values; values = dotenv_values(os.path.join(os.environ["ROOT_DIR"], ".env")); print(values.get("BACKEND_PORT", ""), values.get("FRONTEND_PORT", ""))')
BACKEND_PORT="${BACKEND_PORT:-${ENV_BACKEND_PORT:-8000}}"
FRONTEND_PORT="${FRONTEND_PORT:-${ENV_FRONTEND_PORT:-5173}}"
FRONTEND_ORIGIN="${FRONTEND_ORIGIN:-http://localhost:$FRONTEND_PORT}"

PACKAGE_HASH="$(shasum -a 256 "$ROOT_DIR/frontend/package.json" "$ROOT_DIR/frontend/package-lock.json" | shasum -a 256 | awk '{print $1}')"
if [[ ! -d "$ROOT_DIR/frontend/node_modules" ]] || [[ ! -f "$ROOT_DIR/frontend/node_modules/.safecite-lock-hash" ]] || [[ "$(cat "$ROOT_DIR/frontend/node_modules/.safecite-lock-hash" 2>/dev/null || true)" != "$PACKAGE_HASH" ]]; then
  if [[ -f "$ROOT_DIR/frontend/package-lock.json" ]]; then
    (cd "$ROOT_DIR/frontend" && npm ci)
  else
    (cd "$ROOT_DIR/frontend" && npm install)
  fi
  echo "$PACKAGE_HASH" > "$ROOT_DIR/frontend/node_modules/.safecite-lock-hash"
fi

(cd "$ROOT_DIR" && FRONTEND_ORIGIN="$FRONTEND_ORIGIN" exec "$VENV/bin/uvicorn" app.main:app --app-dir backend --host 0.0.0.0 --port "$BACKEND_PORT") &
BACKEND_PID=$!
(cd "$ROOT_DIR/frontend" && VITE_API_PROXY_TARGET="http://127.0.0.1:$BACKEND_PORT" exec ./node_modules/.bin/vite --host 0.0.0.0 --port "$FRONTEND_PORT") &
FRONTEND_PID=$!

echo "SafeCite API: http://localhost:$BACKEND_PORT/api/health"
echo "SafeCite UI:  http://localhost:$FRONTEND_PORT"
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
  sleep 1
done
