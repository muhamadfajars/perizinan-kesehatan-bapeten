#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PIDFILE="$ROOT/run/bapeten-dev-tester.pid"

if [[ ! -f "$PIDFILE" ]]; then
  echo "Dev Sample Tester tidak berjalan (PID file tidak ditemukan)."
  exit 0
fi

PID="$(cat "$PIDFILE" 2>/dev/null || true)"
if [[ "$PID" =~ ^[0-9]+$ ]] && kill -0 "$PID" 2>/dev/null; then
  PGID="$(ps -p "$PID" -o pgid= 2>/dev/null | tr -d '[:space:]' || true)"
  if [[ "$PGID" == "$PID" ]]; then
    kill -TERM -- "-$PGID" 2>/dev/null || true
  else
    kill -TERM "$PID" 2>/dev/null || true
  fi
  for _ in $(seq 1 15); do
    if ! kill -0 "$PID" 2>/dev/null; then break; fi
    sleep 0.2
  done
  if kill -0 "$PID" 2>/dev/null; then
    kill -KILL -- "-${PGID:-$PID}" 2>/dev/null || kill -KILL "$PID" 2>/dev/null || true
  fi
  echo "Dev Sample Tester (PID $PID) dihentikan."
fi
rm -f "$PIDFILE"
