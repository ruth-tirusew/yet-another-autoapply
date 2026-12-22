#!/usr/bin/env bash
# Starts the web app if it is not running, records the demo, then stops what it started.
# Usage: DEMO_EMAIL=you@x.com DEMO_PASSWORD=... ./demo/run.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
BASE_URL="${BASE_URL:-http://127.0.0.1:8088}"
PID=""
trap '[ -n "$PID" ] && kill "$PID" 2>/dev/null || true' EXIT
if ! curl -fs "$BASE_URL/login" >/dev/null 2>&1; then
  $PY cli.py review serve >/dev/null 2>&1 &
  PID=$!
  for _ in $(seq 30); do curl -fs "$BASE_URL/login" >/dev/null 2>&1 && break; sleep 1; done
fi
curl -fs http://localhost:11434/api/tags >/dev/null || { echo "Ollama is not running (ollama serve)" >&2; exit 1; }
BASE_URL="$BASE_URL" $PY demo/record_demo.py
