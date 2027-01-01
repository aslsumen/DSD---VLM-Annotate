#!/usr/bin/env bash
# VLM Annotate - start / stop / first admin (macOS / Linux).
#
#   scripts/vlm.sh start [--env-file F] [--host H] [--port P] [--detach] [--open-local]
#   scripts/vlm.sh stop  [--env-file F]
#   scripts/vlm.sh admin [--env-file F] [--email E] [--name N] [--password-stdin]
#
# The data source (database + uploads + logs) is chosen by VLM_DATA_DIR, from the
# environment or from --env-file.  Run scripts/setup.sh once first.
# Sign-in is enforced by default. --open-local (or VLM_AUTH_REQUIRED=false) is an
# explicit development-only opt-out; never expose open mode to a network.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"

usage() {
  cat <<'USAGE'
Usage:
  scripts/vlm.sh start [--env-file F] [--host H] [--port P] [--detach] [--open-local]
      Migrate the database, then run the API (default 127.0.0.1:8000) and the worker.
      Foreground: logs stream here, Ctrl+C stops both. --detach: leave them running.
      --open-local: explicit development-only opt-out (VLM_AUTH_REQUIRED=false).
  scripts/vlm.sh stop  [--env-file F]
      Stop the API and worker of that data source.
  scripts/vlm.sh admin [--env-file F] [--email E] [--name N] [--password-stdin]
      Migrate the database, then create an administrator (prompts for missing values).

--env-file F selects another env file instead of the repository .env (it sets
VLM_ENV_FILE); VLM_DATA_DIR inside it moves the database, uploads and logs.
Only one worker may run per GPU machine.
USAGE
}

die() { echo "error: $*" >&2; exit 1; }

CMD="${1:-}"
case "$CMD" in
  start|stop|admin) shift ;;
  -h|--help|help|"") usage; [ -n "$CMD" ] || exit 1; exit 0 ;;
  *) usage >&2; exit 1 ;;
esac

ENV_FILE="" HOST="127.0.0.1" PORT="8000" DETACH=0 OPEN_LOCAL=0
PASS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --env-file) [ $# -ge 2 ] || die "--env-file needs a value"; ENV_FILE="$2"; shift 2 ;;
    --host|--port|--detach|--open-local)
      [ "$CMD" = start ] || die "$1 is only valid for 'start'"
      case "$1" in
        --host) [ $# -ge 2 ] || die "--host needs a value"; HOST="$2"; shift 2 ;;
        --port) [ $# -ge 2 ] || die "--port needs a value"; PORT="$2"; shift 2 ;;
        --detach) DETACH=1; shift ;;
        --open-local) OPEN_LOCAL=1; shift ;;
      esac ;;
    *)
      [ "$CMD" = admin ] || die "unknown option: $1"
      PASS+=("$1"); shift ;;
  esac
done

[ -x "$PY" ] || die "$PY not found; run scripts/setup.sh first"
if [ -n "$ENV_FILE" ]; then
  [ -f "$ENV_FILE" ] || die "env file not found: $ENV_FILE"
  VLM_ENV_FILE="$(cd "$(dirname "$ENV_FILE")" && pwd)/$(basename "$ENV_FILE")"
  export VLM_ENV_FILE
fi
export PYTHONUNBUFFERED=1
cd "$ROOT/backend"

# Fail-closed profile defaults: enforce session auth and run against Alembic-managed
# schema unless explicitly opted out in the environment or the selected env file.
EFFECTIVE_ENV_FILE="${VLM_ENV_FILE:-$ROOT/.env}"
ENV_FILE_TEXT=""
if [ -f "$EFFECTIVE_ENV_FILE" ]; then ENV_FILE_TEXT="$(cat "$EFFECTIVE_ENV_FILE")"; fi
env_file_defines() { printf '%s\n' "$ENV_FILE_TEXT" | grep -Eq "^[[:space:]]*$1[[:space:]]*="; }
if [ "$OPEN_LOCAL" = 1 ]; then export VLM_AUTH_REQUIRED=false; fi
if [ -z "${VLM_AUTH_REQUIRED+x}" ] && ! env_file_defines VLM_AUTH_REQUIRED; then
  export VLM_AUTH_REQUIRED=true
fi
if [ -z "${VLM_AUTO_CREATE_SCHEMA+x}" ] && ! env_file_defines VLM_AUTO_CREATE_SCHEMA; then
  export VLM_AUTO_CREATE_SCHEMA=false
fi
if [ -z "${VLM_API_TOKEN+x}" ] && ! env_file_defines VLM_API_TOKEN; then
  export VLM_API_TOKEN=""
fi

# Ask the app which data source and security profile are live (also creates the data dir).
INFO="$("$PY" -c '
from sqlalchemy.engine import make_url
from app.config import get_settings
s = get_settings()
print(s.data_dir)
print(make_url(s.database_url).render_as_string(hide_password=True))
print(s.auth_required)
print(bool(s.api_token))
print(s.vlm_adapter)
')" || die "cannot load settings (check VLM_ENV_FILE / VLM_DATA_DIR)"
DATA_DIR="$(printf '%s\n' "$INFO" | sed -n 1p)"
DB_URL="$(printf '%s\n' "$INFO" | sed -n 2p)"
AUTH_REQUIRED="$(printf '%s\n' "$INFO" | sed -n 3p)"
API_TOKEN_SET="$(printf '%s\n' "$INFO" | sed -n 4p)"
ADAPTER_NAME="$(printf '%s\n' "$INFO" | sed -n 5p)"
RUN_DIR="$DATA_DIR/run"
LOG_DIR="$DATA_DIR/logs"
API_PID="$RUN_DIR/api.pid"
WORKER_PID="$RUN_DIR/worker.pid"

show_source() {
  echo "Data dir: $DATA_DIR"
  echo "Database: $DB_URL"
  if [ "$AUTH_REQUIRED" = "True" ]; then
    echo "Auth mode: REQUIRED (session sign-in; interactive API docs off unless VLM_EXPOSE_API_DOCS=true)"
  else
    echo "Auth mode: OPEN LOCAL DEVELOPMENT (no sign-in; explicit opt-out; never expose to a network)"
  fi
  if [ "$API_TOKEN_SET" = "True" ]; then
    echo "Warning: VLM_API_TOKEN is set; browsers cannot stream media under the static token (R-18)."
  fi
  echo "Adapter: $ADAPTER_NAME"
}

migrate() {
  local out
  out="$("$PY" -m alembic upgrade head 2>&1)" || { echo "$out" >&2; die "database migration failed"; }
}

# alive PIDFILE PATTERN: the pid is live and still looks like our process.
alive() {
  local pid
  pid="$(cat "$1" 2>/dev/null)" || return 1
  [ -n "$pid" ] && ps -p "$pid" -o command= 2>/dev/null | grep -q -- "$2"
}

# stop_one PIDFILE PATTERN: TERM, wait up to 10 s, then KILL; remove the pid file.
stop_one() {
  local pid i=0
  if alive "$1" "$2"; then
    pid="$(cat "$1")"
    kill "$pid" 2>/dev/null || true
    while alive "$1" "$2" && [ "$i" -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
    if alive "$1" "$2"; then kill -9 "$pid" 2>/dev/null || true; fi
  fi
  rm -f "$1"
}

stop_all() {
  stop_one "$API_PID" uvicorn
  stop_one "$WORKER_PID" app.worker
}

case "$CMD" in
  admin)
    show_source
    migrate
    exec "$PY" -m app.cli create-admin ${PASS[@]+"${PASS[@]}"}
    ;;

  stop)
    stop_all
    echo "Stopped (data dir: $DATA_DIR)"
    ;;

  start)
    show_source
    if alive "$API_PID" uvicorn || alive "$WORKER_PID" app.worker; then
      die "already running for this data dir (pid files in $RUN_DIR); only one worker may run per GPU machine. Stop it first: scripts/vlm.sh stop${ENV_FILE:+ --env-file $ENV_FILE}"
    fi
    "$PY" "$ROOT/scripts/check_port.py" "$HOST" "$PORT" || exit 1
    migrate
    mkdir -p "$RUN_DIR" "$LOG_DIR"
    nohup "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT" \
      >>"$LOG_DIR/api.log" 2>&1 </dev/null &
    echo $! >"$API_PID"
    nohup "$PY" -m app.worker --loop >>"$LOG_DIR/worker.log" 2>&1 </dev/null &
    echo $! >"$WORKER_PID"
    URL="http://$HOST:$PORT"
    STOP_CMD="scripts/vlm.sh stop${ENV_FILE:+ --env-file $ENV_FILE}"

    if [ "$DETACH" = 1 ]; then
      # Wait (up to 30 s) until the API answers; fail if either process dies first.
      HEALTH="http://$([ "$HOST" = 0.0.0.0 ] && echo 127.0.0.1 || echo "$HOST"):$PORT/api/v1/health"
      i=0
      until "$PY" -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=2)' "$HEALTH" 2>/dev/null; do
        i=$((i + 1))
        if [ "$i" -gt 30 ] || ! alive "$API_PID" uvicorn || ! alive "$WORKER_PID" app.worker; then
          stop_all
          echo "error: failed to start; last API log lines:" >&2
          tail -n 15 "$LOG_DIR/api.log" >&2
          exit 1
        fi
        sleep 1
      done
      echo "Running: $URL"
      echo "Logs:    $LOG_DIR/api.log, $LOG_DIR/worker.log"
      echo "Stop:    $STOP_CMD"
      exit 0
    fi

    echo "Running: $URL  (Ctrl+C to stop; logs in $LOG_DIR)"
    tail -n 0 -F "$LOG_DIR/api.log" "$LOG_DIR/worker.log" 2>/dev/null &
    TAIL_PID=$!
    cleanup() { trap - INT TERM EXIT; kill "$TAIL_PID" 2>/dev/null || true; stop_all; }
    trap 'cleanup; exit 0' INT TERM
    trap cleanup EXIT
    while alive "$API_PID" uvicorn && alive "$WORKER_PID" app.worker; do sleep 1; done
    echo "error: the API or the worker exited; stopping the other (see logs in $LOG_DIR)" >&2
    exit 1
    ;;
esac
