#!/usr/bin/env bash
# Séparation Laghouat / Aflou — launcher for Linux / macOS
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Première installation, patientez…"
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi
echo "Application : http://127.0.0.1:8000  (Ctrl+C pour arrêter)"
( sleep 2; (xdg-open http://127.0.0.1:8000 || open http://127.0.0.1:8000) >/dev/null 2>&1 ) &
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
