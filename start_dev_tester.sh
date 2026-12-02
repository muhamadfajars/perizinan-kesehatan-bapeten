#!/usr/bin/env bash
# BAPETEN Kesehatan — Standalone Dev Sample Tester (port 8012).
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="$ROOT/backend"
PIDFILE="$ROOT/run/bapeten-dev-tester.pid"
LOGFILE="$ROOT/logs/bapeten-dev-tester.log"
HOST="${BAPETEN_DEV_HOST:-127.0.0.1}"
PORT="${BAPETEN_DEV_PORT:-8012}"

if [ ! -f "$ROOT/frontend/dist/dev.html" ]; then
  echo 'ERROR: frontend/dist/dev.html belum dibuild. Jalankan (cd frontend && npm run build).' >&2
  exit 1
fi

PYTHON="${BAPETEN_PYTHON:-$BACKEND/.venv/bin/python}"
if [ ! -x "$PYTHON" ]; then
  echo 'ERROR: Python backend belum disiapkan.' >&2
  exit 1
fi

ENV_FILE="$BACKEND/.env"
if [ -f "$ENV_FILE" ]; then
  set -a; source "$ENV_FILE"; set +a
fi

export BAPETEN_FRONTEND_DIST="$ROOT/frontend/dist"
export BAPETEN_DATA_DIR="${BAPETEN_DATA_DIR:-$HOME/bapeten-kesehatan-private-data}"
export BAPETEN_OCR_PAGE_CACHE=1
mkdir -p "$BAPETEN_DATA_DIR" "$ROOT/run" "$ROOT/logs"
chmod 700 "$BAPETEN_DATA_DIR" "$ROOT/run" "$ROOT/logs"

if [ -f "$PIDFILE" ]; then
  OLD_PID="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [[ "$OLD_PID" =~ ^[0-9]+$ ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "Dev Sample Tester sudah berjalan, PID $OLD_PID. Akses: http://127.0.0.1:$PORT/"
    exit 0
  fi
  rm -f "$PIDFILE"
fi

echo "Menjalankan Dev Sample Tester di http://$HOST:$PORT/ ..."
(
  cd "$BACKEND"
  exec setsid "$PYTHON" -m uvicorn app.dev_app:app --host "$HOST" --port "$PORT" --workers 1 < /dev/null >> "$LOGFILE" 2>&1
) &
PID=$!
sleep 0.3
printf '%s\n' "$PID" > "$PIDFILE"

READY=0
for _ in $(seq 1 20); do
  if ! kill -0 "$PID" 2>/dev/null; then break; fi
  if "$PYTHON" - "$PORT" <<'PY' >/dev/null 2>&1
import sys, urllib.request
port = sys.argv[1]
with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/v1/health', timeout=1) as r:
    assert r.status == 200
with urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=1) as r:
    assert r.status == 200 and b'dev-root' in r.read(3000)
PY
  then READY=1; break; fi
  sleep 0.5
done

if [ "$READY" -ne 1 ]; then
  echo "ERROR: Dev Sample Tester gagal siap. Lihat: tail -n 50 '$LOGFILE'" >&2
  bash "$ROOT/stop_dev_tester.sh" || true
  exit 1
fi

echo "Berhasil: PID $PID | http://127.0.0.1:$PORT/"
echo "SSH Tunnel: ssh -L $PORT:127.0.0.1:$PORT USER@HPC -> http://localhost:$PORT/"
echo "Log: $LOGFILE"
