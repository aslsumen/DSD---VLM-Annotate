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
      Wait for any pending start, then stop the API and worker of that data source.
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

# Keep the original child PIDs while supervising. A later start can replace
# the PID files after an external stop, before the foreground loop wakes up.
read_pid() {
  local pid
  if [ ! -e "$1" ] && [ ! -L "$1" ]; then return 0; fi
  if [ -f "$1" ] && [ ! -L "$1" ] && pid="$(cat "$1")" && [[ "$pid" =~ ^[1-9][0-9]*$ ]]; then
    echo "$pid"
  else
    echo "error: invalid or unreadable PID file: $1" >&2
    return 1
  fi
}

alive() {
  [[ "$1" =~ ^[1-9][0-9]*$ ]] && ps -p "$1" -o command= 2>/dev/null | grep -Fq -- "$2"
}

# Before releasing the startup lock, we own the children even if writing a
# PID failed or nohup has not exec'd Python yet. Later, verify process identity.
still_running() {
  if [ "$3" = startup ]; then
    # A child can already be a zombie while the EXIT trap runs. Also
    # exclude a PID that has since been reused by an unrelated process.
    ps -p "$1" -o ppid=,stat= 2>/dev/null | grep -Eq "^[[:space:]]*$$[[:space:]]+[^Z[:space:]]"
  else
    alive "$1" "$2"
  fi
}

stop_one() {
  local file="$1" pattern="$2" pid="$3" mode="$4" i=0 recorded
  if [ "$mode" != startup ]; then
    recorded="$(read_pid "$file")" || return 1
    if [ "$mode" = external ]; then pid="$recorded"; fi
    [ "$pid" = "$recorded" ] || return 0
  fi
  [ -n "$pid" ] || return 0
  if still_running "$pid" "$pattern" "$mode"; then
    kill "$pid" 2>/dev/null || true
    while still_running "$pid" "$pattern" "$mode" && [ "$i" -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
    if still_running "$pid" "$pattern" "$mode"; then
      kill -9 "$pid" 2>/dev/null || true
      i=0
      while still_running "$pid" "$pattern" "$mode" && [ "$i" -lt 20 ]; do sleep 0.1; i=$((i + 1)); done
      if still_running "$pid" "$pattern" "$mode"; then
        echo "error: $pattern (PID $pid) is still running; keeping $file" >&2
        return 1
      fi
    fi
  fi
  recorded="$(read_pid "$file")" || return 1
  if [ "$recorded" = "$pid" ]; then rm -f "$file"; fi
}

stop_all() {
  local failed=0
  stop_one "$API_PID" uvicorn "${2:-}" "$1" || failed=1
  stop_one "$WORKER_PID" app.worker "${3:-}" "$1" || failed=1
  return "$failed"
}

# A different server can claim the port during migration. Only accept this
# launch's response, connecting directly without proxy settings or redirects.
api_ready() {
  "$PY" - "$HOST" "$PORT" "$INSTANCE" <<'PY'
import http.client
import sys

host, port, instance = sys.argv[1:]
host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
conn = http.client.HTTPConnection(host, int(port), timeout=1)
try:
    conn.request("GET", "/api/v1/health")
    response = conn.getresponse()
    ready = response.status == 200 and response.getheader("X-VLM-Instance") == instance
except (OSError, http.client.HTTPException):
    ready = False
finally:
    conn.close()
sys.exit(0 if ready else 1)
PY
}

cleanup() {
  trap - INT TERM EXIT
  if [ -n "$TAIL_PID" ]; then kill "$TAIL_PID" 2>/dev/null || true; fi
  # Foreground supervision releases the startup lock. Serialize cleanup
  # with external stop/restart before checking or removing either PID file.
  if [ "$LOCK_HELD" = 0 ]; then
    enter_lock stop
    stop_all foreground "$API_CHILD" "$WORKER_CHILD"
  else
    stop_all startup "$API_CHILD" "$WORKER_CHILD"
  fi
}

# Hold the same lock through startup and shutdown. A stop during migration
# must wait for the launcher to publish its PIDs or finish cleaning up.
enter_lock() {
  mkdir -p "$RUN_DIR"
  exec 9>"$RUN_DIR/start.lock"
  "$PY" - "$1" <<'PYLOCK'
import fcntl
import sys

try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    if sys.argv[1] == "start":
        sys.exit("error: another start or stop is in progress for this data dir")
    print("Waiting for the current start or stop to finish...", file=sys.stderr)
    fcntl.flock(9, fcntl.LOCK_EX)
PYLOCK
  LOCK_HELD=1
}

if [ "$CMD" = start ] || [ "$CMD" = stop ]; then
  enter_lock "$CMD"
fi

case "$CMD" in
  admin)
    show_source
    migrate
    exec "$PY" -m app.cli create-admin ${PASS[@]+"${PASS[@]}"}
    ;;

  stop)
    stop_all external
    echo "Stopped (data dir: $DATA_DIR)"
    ;;

  start)
    show_source
    mkdir -p "$LOG_DIR"
    previous_api="$(read_pid "$API_PID")"
    previous_worker="$(read_pid "$WORKER_PID")"
    if alive "$previous_api" uvicorn || alive "$previous_worker" app.worker; then
      die "already running for this data dir (pid files in $RUN_DIR); only one worker may run per GPU machine. Stop it first: scripts/vlm.sh stop${ENV_FILE:+ --env-file $ENV_FILE}"
    fi
    "$PY" "$ROOT/scripts/check_port.py" "$HOST" "$PORT" || exit 1
    migrate
    INSTANCE="$("$PY" -c 'import secrets; print(secrets.token_hex(16))')"
    API_CHILD="" WORKER_CHILD="" TAIL_PID=""
    trap cleanup EXIT
    trap 'exit 1' INT TERM
    nohup "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT" \
      --header "X-VLM-Instance:$INSTANCE" 9>&- >>"$LOG_DIR/api.log" 2>&1 </dev/null &
    API_CHILD=$!
    echo "$API_CHILD" >"$API_PID"
    nohup "$PY" -m app.worker --loop 9>&- >>"$LOG_DIR/worker.log" 2>&1 </dev/null &
    WORKER_CHILD=$!
    echo "$WORKER_CHILD" >"$WORKER_PID"
    case "$HOST" in
      *:*) URL="http://[$HOST]:$PORT" ;;
      *) URL="http://$HOST:$PORT" ;;
    esac
    STOP_CMD="scripts/vlm.sh stop${ENV_FILE:+ --env-file $ENV_FILE}"

    deadline=$((SECONDS + 30))
    while true; do
      ready=0
      if api_ready; then ready=1; fi
      if ! alive "$API_CHILD" uvicorn || ! alive "$WORKER_CHILD" app.worker || [ "$SECONDS" -ge "$deadline" ]; then
        echo "error: failed to start; last API and worker log lines:" >&2
        tail -n 15 "$LOG_DIR/api.log" "$LOG_DIR/worker.log" >&2
        exit 1
      fi
      if [ "$ready" = 1 ]; then break; fi
      sleep 0.5
    done
    LOCK_HELD=0
    exec 9>&-
    if [ "$DETACH" = 1 ]; then
      trap - INT TERM EXIT
      echo "Running: $URL"
      echo "Logs:    $LOG_DIR/api.log, $LOG_DIR/worker.log"
      echo "Stop:    $STOP_CMD"
      exit 0
    fi

    trap 'exit 0' INT TERM
    tail -n 0 -F "$LOG_DIR/api.log" "$LOG_DIR/worker.log" 2>/dev/null &
    TAIL_PID=$!
    echo "Running: $URL  (Ctrl+C to stop; logs in $LOG_DIR)"
    while alive "$API_CHILD" uvicorn && alive "$WORKER_CHILD" app.worker; do sleep 1; done
    echo "error: the API or the worker exited; stopping the other (see logs in $LOG_DIR)" >&2
    exit 1
    ;;
esac
