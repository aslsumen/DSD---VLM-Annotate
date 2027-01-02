#!/usr/bin/env bash
# VLM Annotate - start / stop / first admin (macOS / Linux).
#
#   scripts/vlm.sh start [--env-file F] [--host H] [--port P] [--detach] [--open-local] [--lock-timeout S]
#   scripts/vlm.sh stop  [--env-file F] [--lock-timeout S]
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
  scripts/vlm.sh start [--env-file F] [--host H] [--port P] [--detach] [--open-local] [--lock-timeout S]
      Migrate the database, then run the API (default 127.0.0.1:8000) and the worker.
      Foreground: logs stream here, Ctrl+C stops both. --detach: leave them running.
      --open-local: explicit development-only opt-out (VLM_AUTH_REQUIRED=false).
  scripts/vlm.sh stop  [--env-file F] [--lock-timeout S]
      Wait for any pending start, then stop the API and worker of that data source.
      --lock-timeout sets the wait for stop or foreground cleanup (default 120 seconds).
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

LOCK_TIMEOUT=120
ENV_FILE="" HOST="127.0.0.1" PORT="8000" DETACH=0 OPEN_LOCAL=0
PASS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --env-file) [ $# -ge 2 ] || die "--env-file needs a value"; ENV_FILE="$2"; shift 2 ;;
    --lock-timeout)
      [ "$CMD" != admin ] && [ $# -ge 2 ] && [[ "$2" =~ ^[1-9][0-9]{0,4}$ ]] && [ "$2" -le 86400 ] ||
        die "--lock-timeout requires 1-86400 seconds for start or stop"
      LOCK_TIMEOUT="$2"; shift 2 ;;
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

# Print the launch ID stored next to a PID file.
read_launch() {
  local saved marker stamp
  [ -f "$1.owner" ] && [ ! -L "$1.owner" ] || return 1
  read -r saved marker stamp 2>/dev/null <"$1.owner" || return 1
  [[ "$marker" =~ ^[0-9a-f]{32}$ ]] || return 1
  echo "$marker"
}

# Exit status: 0 = verified, 1 = gone, 2 = cannot safely identify.
# Use a fixed locale and timezone so another shell can compare start times.
inspect_process() {
  local row state day month date clock year command
  if ! row="$(LC_ALL=C TZ=UTC0 ps -ww -p "$1" -o stat= -o lstart= -o command= 2>/dev/null)"; then
    # ps also fails when the process has exited. Only ESRCH confirms that.
    if "$PY" - "$1" <<'PY'
import os, sys
try:
    os.kill(int(sys.argv[1]), 0)
except ProcessLookupError:
    sys.exit(0)
except (OSError, OverflowError):
    pass
sys.exit(1)
PY
    then return 1; fi
    return 2
  fi
  read -r state day month date clock year command <<<"$row"
  [[ "$state" = Z* ]] && return 1
  [[ "$year" =~ ^[0-9]{4}$ && -n "$command" ]] || return 2
  STARTED="$day $month $date $clock $year"
  COMMAND_LINE="$command"
}

alive() {
  local pid="$1" module="$2" file="$3" marker="" saved="" stamp="" STARTED COMMAND_LINE
  [ -n "$pid" ] || return 1
  inspect_process "$pid" || return $?
  [ -f "$file.owner" ] && [ ! -L "$file.owner" ] || return 2
  read -r saved marker stamp 2>/dev/null <"$file.owner" || return 2
  [[ "$saved" = "$pid" && "$stamp" = "$STARTED" && "$marker" =~ ^[0-9a-f]{32}$ ]] || return 2
  # The foreground loop must not start supervising a replacement launch.
  [ -z "${4:-}" ] || [ "$marker" = "$4" ] || return 2
  [[ " $COMMAND_LINE " = *" -X vlm_launch=$marker -m $module "* ]] || return 2
  return 0
}

# A failed launch still holds the startup lock. The shell's own job table
# identifies its children even before exec, PID publication or a working ps.
still_running() {
  if [ "$3" = startup ]; then
    local child
    if child="$(ps -p "$1" -o ppid= -o stat= 2>/dev/null)"; then
      [[ "$child" =~ ^[[:space:]]*$$[[:space:]]+[^Z[:space:]] ]]
    else
      kill -0 "$1" 2>/dev/null && jobs -pr | grep -Fxq "$1"
    fi
  else
    alive "$1" "$2" "$4"
  fi
}

stop_one() {
  local file="$1" pattern="$2" pid="$3" mode="$4" launch="$5" i=0 recorded status owner
  if [ "$mode" != startup ]; then
    recorded="$(read_pid "$file")" || return 1
    if [ "$mode" = external ]; then pid="$recorded"; fi
    [ "$pid" = "$recorded" ] || return 0
  fi
  [ -n "$pid" ] || return 0
  if [ "$mode" = foreground ]; then
    # A replacement launch can reuse the same numeric PID. Its records are
    # valid, so only the original launch ID tells the two apart.
    if ! owner="$(read_launch "$file")"; then
      echo "error: cannot verify $pattern (PID $pid); keeping $file" >&2
      return 1
    fi
    [ "$owner" = "$launch" ] || return 0
  fi
  while true; do
    status=0
    still_running "$pid" "$pattern" "$mode" "$file" || status=$?
    case "$status" in
      1) break ;;
      0) ;;
      *)
        # An exiting process loses its command line in ps before it disappears.
        # After TERM, allow it time to go, but never signal it while unverified.
        if [ "$i" = 0 ] || [ "$i" -ge 120 ]; then
          echo "error: cannot verify $pattern (PID $pid); keeping $file" >&2
          return 1
        fi ;;
    esac
    case "$status:$i" in
      0:0) kill "$pid" 2>/dev/null || true ;;
      0:100) kill -9 "$pid" 2>/dev/null || true ;;
      0:120) echo "error: $pattern (PID $pid) is still running; keeping $file" >&2; return 1 ;;
    esac
    sleep 0.1
    i=$((i + 1))
  done
  recorded="$(read_pid "$file")" || return 1
  if [ "$recorded" = "$pid" ]; then rm -f "$file" "$file.owner"; fi
}

stop_all() {
  local failed=0
  stop_one "$API_PID" uvicorn "${2:-}" "$1" "${4:-}" || failed=1
  stop_one "$WORKER_PID" app.worker "${3:-}" "$1" "${4:-}" || failed=1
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
    stop_all foreground "$API_CHILD" "$WORKER_CHILD" "$INSTANCE"
  else
    stop_all startup "$API_CHILD" "$WORKER_CHILD"
  fi
}

# Hold the same lock through startup and shutdown. A stop during migration
# must wait for the launcher to publish its PIDs or finish cleaning up.
enter_lock() {
  mkdir -p "$RUN_DIR"
  exec 9>"$RUN_DIR/start.lock"
  "$PY" - "$1" "$LOCK_TIMEOUT" <<'PYLOCK'
import fcntl
import sys
import time

deadline = time.monotonic() + int(sys.argv[2])
waiting = False
while True:
    try:
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if sys.argv[1] == "start":
            sys.exit("error: another start or stop is in progress for this data dir")
        if not waiting:
            print("Waiting for the current start or stop to finish...", file=sys.stderr)
            waiting = True
        if time.monotonic() >= deadline:
            sys.exit(f"error: timed out after {sys.argv[2]} seconds waiting for the launcher lock")
        time.sleep(0.1)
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
    api_status=0 worker_status=0
    alive "$previous_api" uvicorn "$API_PID" || api_status=$?
    alive "$previous_worker" app.worker "$WORKER_PID" || worker_status=$?
    if [ "$api_status" = 2 ] || [ "$worker_status" = 2 ]; then
      die "cannot verify existing processes in $RUN_DIR; check their identity before restarting"
    fi
    if [ "$api_status" = 0 ] || [ "$worker_status" = 0 ]; then
      die "already running for this data dir (pid files in $RUN_DIR); only one worker may run per GPU machine. Stop it first: scripts/vlm.sh stop${ENV_FILE:+ --env-file $ENV_FILE}"
    fi
    "$PY" "$ROOT/scripts/check_port.py" "$HOST" "$PORT" || exit 1
    migrate
    INSTANCE="$("$PY" -c 'import secrets; print(secrets.token_hex(16))')"
    API_CHILD="" WORKER_CHILD="" TAIL_PID=""
    trap cleanup EXIT
    trap 'exit 1' INT TERM
    # Each child retains the lock until both records are published and exec closes fd 9.
    nohup "$PY" "$ROOT/scripts/launch_posix.py" "$API_PID" "$PY" "$INSTANCE" \
      uvicorn app.main:app --host "$HOST" --port "$PORT" \
      --header "X-VLM-Instance:$INSTANCE" >>"$LOG_DIR/api.log" 2>&1 </dev/null &
    API_CHILD=$!
    nohup "$PY" "$ROOT/scripts/launch_posix.py" "$WORKER_PID" "$PY" "$INSTANCE" \
      app.worker --loop >>"$LOG_DIR/worker.log" 2>&1 </dev/null &
    WORKER_CHILD=$!
    case "$HOST" in
      *:*) URL="http://[$HOST]:$PORT" ;;
      *) URL="http://$HOST:$PORT" ;;
    esac
    STOP_CMD="scripts/vlm.sh stop${ENV_FILE:+ --env-file $ENV_FILE}"

    deadline=$((SECONDS + 30))
    while true; do
      ready=0
      if api_ready; then ready=1; fi
      if ! kill -0 "$API_CHILD" 2>/dev/null || ! kill -0 "$WORKER_CHILD" 2>/dev/null || [ "$SECONDS" -ge "$deadline" ]; then
        echo "error: failed to start; last API and worker log lines:" >&2
        tail -n 15 "$LOG_DIR/api.log" "$LOG_DIR/worker.log" >&2
        exit 1
      fi
      if [ "$ready" = 1 ] && [ "$(read_launch "$WORKER_PID")" = "$INSTANCE" ] &&
         [ "$(read_pid "$WORKER_PID")" = "$WORKER_CHILD" ]; then
        break
      fi
      sleep 0.5
    done
    alive "$API_CHILD" uvicorn "$API_PID" "$INSTANCE" || die "cannot verify API identity"
    alive "$WORKER_CHILD" app.worker "$WORKER_PID" "$INSTANCE" || die "cannot verify worker identity"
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
    while alive "$API_CHILD" uvicorn "$API_PID" "$INSTANCE" &&
      alive "$WORKER_CHILD" app.worker "$WORKER_PID" "$INSTANCE"; do sleep 1; done
    echo "error: the API or the worker exited; stopping the other (see logs in $LOG_DIR)" >&2
    exit 1
    ;;
esac
