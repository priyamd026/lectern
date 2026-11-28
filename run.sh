#!/usr/bin/env bash
# First run: creates a virtual environment and installs everything. Then starts the app.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
fi
[ -f .env ] || { cp .env.example .env; echo "Created .env. Put your GROQ_API_KEY in it, then run ./run.sh again."; exit 1; }
echo "Open http://localhost:8000"
exec .venv/bin/uvicorn app.api:app --host 127.0.0.1 --port 8000
