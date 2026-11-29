#!/usr/bin/env bash
# VLM Annotate - start / stop / first admin (macOS / Linux).
#
#   scripts/vlm.sh start [--env-file F] [--host H] [--port P] [--detach]
#   scripts/vlm.sh stop  [--env-file F]
#   scripts/vlm.sh admin [--env-file F] [--email E] [--name N] [--password-stdin]
#
# The data source (database + uploads + logs) is chosen by VLM_DATA_DIR, from the
# environment or from --env-file.  Run scripts/setup.sh once first.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"

usage() {
  cat <<'USAGE'
Usage:
  scripts/vlm.sh start [--env-file F] [--host H] [--port P] [--detach]
      Migrate the database, then run the API (default 127.0.0.1:8000) and the worker.
      Foreground: logs stream here, Ctrl+C stops both. --detach: leave them running.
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

ENV_FILE="" HOST="127.0.0.1" PORT="8000" DETACH=0
PASS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --env-file) [ $# -ge 2 ] || die "--env-file needs a value"; ENV_FILE="$2"; shift 2 ;;
    --host|--port|--detach)
      [ "$CMD" = start ] || die "$1 is only valid for 'start'"
      case "$1" in
        --host) [ $# -ge 2 ] || die "--host needs a value"; HOST="$2"; shift 2 ;;
        --port) [ $# -ge 2 ] || die "--port needs a value"; PORT="$2"; shift 2 ;;
        --detach) DETACH=1; shift ;;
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

# Ask the app which data source is live (also creates the data dir).
INFO="$("$PY" -c '
from sqlalchemy.engine import make_url
from app.config import get_settings
s = get_settings()
print(s.data_dir)
print(make_url(s.database_url).render_as_string(hide_password=True))
')" || die "cannot load settings (check VLM_ENV_FILE / VLM_DATA_DIR)"
DATA_DIR="$(printf '%s\n' "$INFO" | sed -n 1p)"
DB_URL="$(printf '%s\n' "$INFO" | sed -n 2p)"
RUN_DIR="$DATA_DIR/run"
LOG_DIR="$DATA_DIR/logs"
API_PID="$RUN_DIR/api.pid"
WORKER_PID="$RUN_DIR/worker.pid"

show_source() {
  echo "Data dir: $DATA_DIR"
  echo "Database: $DB_URL"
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
