#!/usr/bin/env bash
# VLM Annotate - one-command setup for macOS / Linux.
#
# Usage (from the repository root):
#   bash scripts/setup.sh
#   SKIP_FRONTEND=1 bash scripts/setup.sh
#   SKIP_INSTALL=1 bash scripts/setup.sh    (deps already installed)
#
# Installs backend dependencies into .venv, applies Alembic migrations, and
# (unless SKIP_FRONTEND=1) installs and builds the React UI.
# It never deletes data and never touches .env.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
echo "VLM Annotate setup - $ROOT"

VENV_PY="$ROOT/.venv/bin/python"
PYTHON_BIN="${PYTHON:-python3}"
if [ -e "$VENV_PY" ] || [ -L "$VENV_PY" ]; then
  PYTHON_BIN="$VENV_PY"
  if [ ! -x "$PYTHON_BIN" ]; then
    echo "Existing .venv cannot run Python. Move it aside and rerun setup." >&2
    exit 1
  fi
elif ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Python not found. Install Python 3.12-3.14 and retry." >&2
  exit 1
fi
if ! "$PYTHON_BIN" -c 'import sys; sys.exit(0 if (3, 12) <= sys.version_info[:2] < (3, 15) else 1)'; then
  echo "Python 3.12-3.14 required. Check $PYTHON_BIN." >&2
  if [ "$PYTHON_BIN" = "$VENV_PY" ]; then
    echo "Existing .venv is incompatible. Move it aside and rerun setup." >&2
  fi
  exit 1
fi
echo "$("$PYTHON_BIN" --version) OK"

if [ "${SKIP_FRONTEND:-0}" != "1" ]; then
  if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    echo "Node.js and npm are required. Install Node.js 24 LTS or set SKIP_FRONTEND=1." >&2
    exit 1
  fi
  node scripts/check_node_version.cjs
fi

if [ ! -x "$VENV_PY" ]; then
  echo "Creating .venv ..."
  "$PYTHON_BIN" -m venv .venv
fi

if [ "${SKIP_INSTALL:-0}" != "1" ]; then
  echo "Installing backend dependencies ..."
  # Every pip call is bounded on purpose. Without these flags pip can block forever without printing
  # anything: a stale cache lock left by a killed install, a black-holed index that it retries
  # silently, or the update check it makes on exit.
  PIP_FLAGS="--disable-pip-version-check --no-input --timeout 20 --retries 2 --no-cache-dir"
  # Not fatal: with the lockfile already satisfied, setup must still work offline.
  # shellcheck disable=SC2086
  "$VENV_PY" -m pip install --upgrade pip $PIP_FLAGS ||
    echo "pip self-upgrade failed - continuing with the installed pip" >&2
  # shellcheck disable=SC2086
  if ! "$VENV_PY" -m pip install -r backend/requirements.lock.txt $PIP_FLAGS; then
    echo "" >&2
    echo "pip install failed." >&2
    echo "If it printed nothing, see README Troubleshooting: 'pip install stalls silently'." >&2
    exit 1
  fi
fi

echo "Applying database migrations ..."
if ! (cd backend && "$VENV_PY" -m alembic upgrade head); then
  echo ""
  echo "Migration failed." >&2
  echo "Most common cause: the API was started before migrations, so data/vlm_annotate.db" >&2
  echo "exists without Alembic's version row. Stop the API/worker, delete" >&2
  echo "data/vlm_annotate.db (development only) and rerun this script." >&2
  exit 1
fi

if [ "${SKIP_FRONTEND:-0}" != "1" ]; then
  echo "Installing and building the frontend ..."
  (cd frontend && npm ci && npm run build)
fi

echo ""
echo "Setup complete. Next:"
echo "  1) scripts/vlm.sh admin    # create the first administrator (once per data dir)"
echo "  2) scripts/vlm.sh start    # API + worker  (--detach to background, 'stop' to stop)"
echo "Then open http://127.0.0.1:8000"
echo "The real GPU engine is optional: see video_grounding/README.md."
