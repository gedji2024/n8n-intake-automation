#!/usr/bin/env bash
# Runs a private PostgreSQL server in .runtime/pg for this project (no root needed).
# Needs the PostgreSQL server binaries (Debian/Ubuntu: sudo apt install postgresql).
set -euo pipefail
cd "$(dirname "$0")/.."
BIN=$(dirname "$(command -v initdb || ls /usr/lib/postgresql/*/bin/initdb | sort -V | tail -1)")
DATA=$PWD/.runtime/pg
case "${1:-}" in
  start)
    # user:password@host:port/database, taken from .env
    URL=$(grep '^DATABASE_URL=' .env | cut -d= -f2-)
    [[ $URL =~ ^postgresql://([^:]+):([^@]+)@[^:]+:([0-9]+)/(.+)$ ]]
    USER_=${BASH_REMATCH[1]} PASS=${BASH_REMATCH[2]} PORT=${BASH_REMATCH[3]} DB=${BASH_REMATCH[4]}
    if [ ! -d "$DATA" ]; then
      "$BIN/initdb" -D "$DATA" -U "$USER_" --pwfile=<(echo "$PASS") -A scram-sha-256 -E UTF8 --no-locale >/dev/null
    fi
    "$BIN/pg_ctl" -D "$DATA" -l .runtime/pg.log -w \
      -o "-p $PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=''" start >/dev/null
    export PGPASSWORD=$PASS
    CONNECT=(-h 127.0.0.1 -p "$PORT" -U "$USER_")
    "$BIN/psql" "${CONNECT[@]}" -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$DB'" | grep -q 1 \
      || "$BIN/createdb" "${CONNECT[@]}" "$DB"
    echo "postgres: up on port $PORT" ;;
  stop) "$BIN/pg_ctl" -D "$DATA" -m fast stop ;;
  *) echo "usage: $0 start|stop"; exit 1 ;;
esac
