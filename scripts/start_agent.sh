#!/usr/bin/env bash
# start_agent.sh -- start the TRID3NT server (trid3nt_server) for local dev
# Loads .env.local (keys and secrets), starts the agent via python -m trid3nt_server.main
# Host, port, log file, docker engine and model are settings the daemon reads itself.
# Writes PID to ./run/agent.pid (setsid/nohup style)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$REPO_ROOT/venvs/agent/bin/python"
LOG_FILE="$REPO_ROOT/logs/agent.log"
# Boot-only capture. Python owns agent.log via a RotatingFileHandler, so this
# script must not pipe routine output into it: that would double-write and race
# the handler's own rotation. BOOT_LOG_FILE catches ONLY stderr (Python's
# console handler targets stdout explicitly; stdout is discarded below), so a
# pre-logging-init crash traceback lands here and routine logging never does.
# Truncated fresh each start.
BOOT_LOG_FILE="$REPO_ROOT/logs/agent_boot.log"
PID_FILE="$REPO_ROOT/run/agent.pid"
ENV_FILE="$REPO_ROOT/.env.local"

mkdir -p "$REPO_ROOT/logs" "$REPO_ROOT/run" "$REPO_ROOT/data/persistence"

if [ ! -x "$PYTHON" ]; then
  echo "[start_agent] ERROR: venv not found at $PYTHON -- run 'make venv' first" >&2
  exit 1
fi

if [ ! -f "$ENV_FILE" ]; then
  echo "[start_agent] ERROR: $ENV_FILE not found" >&2
  exit 1
fi

# Stop any existing instance
if [ -f "$PID_FILE" ]; then
  OLD_PID=$(cat "$PID_FILE")
  if kill -0 "$OLD_PID" 2>/dev/null; then
    echo "[start_agent] stopping existing agent (pid $OLD_PID)..."
    kill "$OLD_PID" && sleep 1
  fi
  rm -f "$PID_FILE"
fi

echo "[start_agent] loading $ENV_FILE..."

# Build env from .env.local (export all vars)
set -a
# shellcheck source=/dev/null
source "$ENV_FILE"
set +a

echo "[start_agent] starting agent (ports from the AGENT_PORT setting)..."
echo "[start_agent] logs -> the AGENT_LOG_FILE setting, by default $LOG_FILE (rotated at the Python logging layer, ~10MB x3); boot crashes -> $BOOT_LOG_FILE"

setsid nohup "$PYTHON" -m trid3nt_server.main \
  >/dev/null 2>"$BOOT_LOG_FILE" &

AGENT_PID=$!
echo "$AGENT_PID" > "$PID_FILE"
echo "[start_agent] agent PID=$AGENT_PID (pidfile: $PID_FILE)"

# Wait briefly and verify it didn't immediately crash
sleep 2
if ! kill -0 "$AGENT_PID" 2>/dev/null; then
  echo "[start_agent] ERROR: agent process died immediately -- check $BOOT_LOG_FILE and $LOG_FILE" >&2
  cat "$BOOT_LOG_FILE" | tail -20 >&2
  exit 1
fi


TOKEN_FILE="${TRID3NT_HOME:-$HOME/.trid3nt}/access_token"
echo "[start_agent] server token -> $TOKEN_FILE (paste it into the plugin's Settings > Server token)"

echo "[start_agent] agent is running -- tail $LOG_FILE to follow startup"
