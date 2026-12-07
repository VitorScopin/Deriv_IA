#!/usr/bin/env bash
# DERIV IA: prepara e inicia tudo (Linux/macOS)
set -euo pipefail
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "Instale o Python 3.11+"; exit 1; }
command -v npm >/dev/null || { echo "Instale o Node.js 22+"; exit 1; }
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
[ -f .env ] || cp .env.example .env
[ -d node_modules/vite ] || npm install
.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000 &
SERVER=$!
trap 'kill $SERVER 2>/dev/null' EXIT
(sleep 6; (xdg-open http://127.0.0.1:5173 || open http://127.0.0.1:5173) >/dev/null 2>&1 || true) &
npm run dev
