#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
unset PGHOST PGHOSTADDR PGDATABASE PGUSER PGPASSWORD PGSERVICE PGOPTIONS PGPORT
mkdir -p .local
[[ ! -L .local && -O .local ]] || exit 1
chmod 700 .local
db="$PWD/.local/db"
sock="$PWD/.local"
# Stay below macOS's Unix socket path limit even in deeply nested checkouts.
if (( ${#sock} > 78 )); then
  sock="/private/tmp/du-$(id -u)-$(stat -f '%i' .local)"
  if [[ ! -d "$sock" ]]; then mkdir -m700 "$sock"; fi
  [[ -O "$sock" && ! -L "$sock" && $(stat -f '%Lp' "$sock") == 700 ]] || exit 1
fi
if [[ "${1:-}" == stop ]]; then
  pg_ctl -D "$db" -m fast stop
  exit
fi
if [[ ! -f "$db/PG_VERSION" ]]; then
  initdb -D "$db" --no-locale -E UTF8 -U postgres -A trust > .local/init.log
fi
if ! pg_ctl -D "$db" status >/dev/null; then
  pg_ctl -D "$db" -l "$PWD/.local/postgres.log" -o "-k '$sock' -c listen_addresses='' -c unix_socket_permissions=0700" -w start
fi
printf '%s' "$sock" > .local/socket
psql -X -q -h "$sock" -U postgres -d postgres -v ON_ERROR_STOP=1 -1 -f ../supabase/schema.sql -f memory.sql
