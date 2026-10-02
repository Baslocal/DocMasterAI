#!/usr/bin/env bash
# dm-flux worker container entrypoint: wait for PostgreSQL + Redis, then run
# the OCR pipeline worker. Migrations are owned by dm-core; the worker only
# waits for schema readiness.
set -euo pipefail

cd /opt/docmaster/core

DB_HOST="${DM_DB_HOST:-postgres}"
DB_PORT="${DM_DB_PORT:-5432}"

echo "[dm-flux] waiting for PostgreSQL and schema readiness..."
for i in $(seq 1 90); do
    if python - <<'PY'
import os, sys
import asyncio
import asyncpg

async def check():
    try:
        conn = await asyncpg.connect(
            host=os.environ.get("DM_DB_HOST", "postgres"),
            port=int(os.environ.get("DM_DB_PORT", "5432")),
            user=os.environ.get("DM_DB_USER", "dm_app"),
            password=os.environ.get("DM_DB_PASSWORD", ""),
            database=os.environ.get("DM_DB_NAME", "dm_vault"),
            timeout=3,
        )
        ok = await conn.fetchval(
            "SELECT to_regclass('dm_core.documents') IS NOT NULL"
        )
        await conn.close()
        return bool(ok)
    except Exception:
        return False

sys.exit(0 if asyncio.run(check()) else 1)
PY
    then
        echo "[dm-flux] schema ready."
        break
    fi
    sleep 2
done

echo "[dm-flux] starting dm-ocr-worker (${DM_WORKER_ID:-dm-ocr-worker-0})"
exec python -m docmaster.worker
