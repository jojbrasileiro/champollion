#!/usr/bin/env bash
# Boot do backend Atalia. Cria venv na primeira execução.
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "→ criando venv"
  python3 -m venv .venv
  ./.venv/bin/pip install -q --upgrade pip
  ./.venv/bin/pip install -q -r requirements.txt
fi

if [ ! -f ".env" ]; then
  echo "→ copiando .env.example para .env (edite com suas chaves)"
  cp .env.example .env
fi

exec ./.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
