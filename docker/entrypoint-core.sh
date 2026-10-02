#!/usr/bin/env bash
# dm-core container entrypoint: wait for PostgreSQL, apply migrations, serve API.
set -euo pipefail

cd /opt/docmaster/core

DB_HOST="${DM_DB_HOST:-postgres}"
DB_PORT="${DM_DB_PORT:-5432}"

echo "[dm-core] waiting for PostgreSQL at ${DB_HOST}:${DB_PORT}..."
for i in $(seq 1 60); do
    if python - "$DB_HOST" "$DB_PORT" <<'PY'
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
try:
    with socket.create_connection((host, port), timeout=2):
        sys.exit(0)
except OSError:
    sys.exit(1)
PY
    then
        echo "[dm-core] PostgreSQL is reachable."
        break
    fi
    sleep 2
done

echo "[dm-core] applying Alembic migrations (upgrade head)..."
alembic -c /opt/docmaster/core/alembic.ini upgrade head

echo "[dm-core] starting Uvicorn on ${DM_APP_HOST:-0.0.0.0}:${DM_APP_PORT:-8080}"
exec uvicorn docmaster.app:app \
    --host "${DM_APP_HOST:-0.0.0.0}" \
    --port "${DM_APP_PORT:-8080}" \
    --workers "${DM_UVICORN_WORKERS:-1}" \
    --proxy-headers
