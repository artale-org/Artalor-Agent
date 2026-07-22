#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Artalor v1 — test harness
#
# Loads API keys from the project-root .token file, exports them as the env
# vars the server/tools expect (OPENAI_API_KEY / REPLICATE_API_TOKEN), starts
# the Flask server on an IPv6 dual-stack socket (required by the mlx workspace
# proxy), picks a free port in the proxy-exportable range 9004-9010, and health
# checks it.
#
# Usage:
#   ./run_test.sh                 # start server (background), print PID + port
#   ./run_test.sh --foreground    # run in foreground (Ctrl-C to stop)
#   ./run_test.sh --stop          # stop a previously started test server
#
# The chosen port is written to backend/.test_server_port and the PID to
# backend/.test_server.pid so other scripts / the integration worker can reuse.
# ---------------------------------------------------------------------------
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$BACKEND_DIR/.." && pwd)"
TOKEN_FILE="$PROJECT_ROOT/.token"
VENV_PY="$BACKEND_DIR/.venv/bin/python"
PORT_FILE="$BACKEND_DIR/.test_server_port"
PID_FILE="$BACKEND_DIR/.test_server.pid"
LOG_FILE="/tmp/artalor_v1_server.log"

stop_server() {
  if [[ -f "$PID_FILE" ]]; then
    local pid; pid="$(cat "$PID_FILE")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      sleep 1
      echo "Stopped test server (PID $pid)."
    fi
    rm -f "$PID_FILE"
  else
    echo "No PID file; nothing to stop."
  fi
}

if [[ "${1:-}" == "--stop" ]]; then
  stop_server
  exit 0
fi

# --- load keys from .token ---
if [[ ! -f "$TOKEN_FILE" ]]; then
  echo "ERROR: token file not found at $TOKEN_FILE" >&2
  echo "Create it with two lines:" >&2
  echo "  replicate_api=r8_..." >&2
  echo "  openai_api=sk-..." >&2
  exit 1
fi

REPLICATE_VAL="$(grep -E '^replicate_api=' "$TOKEN_FILE" | head -1 | cut -d= -f2- || true)"
OPENAI_VAL="$(grep -E '^openai_api=' "$TOKEN_FILE" | head -1 | cut -d= -f2- || true)"

if [[ -z "$OPENAI_VAL" || -z "$REPLICATE_VAL" ]]; then
  echo "ERROR: .token must contain both replicate_api= and openai_api= lines" >&2
  exit 1
fi

export OPENAI_API_KEY="$OPENAI_VAL"
export REPLICATE_API_TOKEN="$REPLICATE_VAL"
echo "Loaded API keys from .token (OpenAI + Replicate)."

# --- pick a free port in the proxy-exportable range 9004-9010 ---
pick_port() {
  for p in 9004 9005 9006 9007 9008 9009 9010; do
    if ! ss -ltn 2>/dev/null | grep -qE "[:.]$p\b"; then
      echo "$p"; return 0
    fi
  done
  echo ""; return 1
}
PORT="$(pick_port || true)"
if [[ -z "$PORT" ]]; then
  echo "ERROR: no free port in 9004-9010" >&2
  exit 1
fi
echo "$PORT" > "$PORT_FILE"
echo "Selected port: $PORT"

# --- start server (IPv6 dual-stack) ---
START_CMD="import server; server.app.run(host='::', port=$PORT, debug=False, use_reloader=False)"

if [[ "${1:-}" == "--foreground" ]]; then
  echo "Starting server in foreground on [::]:$PORT ..."
  cd "$BACKEND_DIR"
  exec "$VENV_PY" -c "$START_CMD"
fi

# background
cd "$BACKEND_DIR"
setsid nohup "$VENV_PY" -c "$START_CMD" > "$LOG_FILE" 2>&1 < /dev/null &
SERVER_PID=$!
echo "$SERVER_PID" > "$PID_FILE"
echo "Server starting (PID $SERVER_PID), log: $LOG_FILE"

# --- health check ---
sleep 5
for i in $(seq 1 10); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/" || echo 000)"
  if [[ "$code" == "200" ]]; then
    echo "Health check OK (HTTP 200) on port $PORT."
    echo ""
    echo "  Local:  http://127.0.0.1:$PORT/"
    echo "  To expose a public URL:  mlx export --port $PORT --public"
    exit 0
  fi
  sleep 2
done

echo "Health check FAILED. Last log lines:" >&2
tail -20 "$LOG_FILE" >&2
exit 1
