#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
unset PGHOST PGHOSTADDR PGDATABASE PGUSER PGPASSWORD PGSERVICE PGOPTIONS PGPORT
unset RUA_API_TOKEN RUA_ROBOT RUA_LIVE OPENAI_API_KEY SUPABASE_URL SUPABASE_KEY
uv sync --frozen --project . --python 3.14
bash prepare.sh
bash db.sh
exec .venv/bin/python server.py "$@"
