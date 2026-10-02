#!/usr/bin/env bash
# DocMaster — one-shot health snapshot (cron companion to dm-sentinel.service).
set -uo pipefail
DM_BASE="${DM_BASE_DIR:-/opt/docmaster}"
ENV_FILE="${DM_ENV_FILE:-$DM_BASE/vault/.env}"
[ -f "$ENV_FILE" ] && { set -a; . "$ENV_FILE"; set +a; }
PY="$DM_BASE/core/.venv/bin/python"
[ -x "$PY" ] || PY="python3"
"$PY" - <<'PY'
import asyncio
from docmaster.db import create_pool, close_pool
from docmaster.services import sentinel

async def main():
    await create_pool()
    try:
        await sentinel.health(persist=True)
    finally:
        await close_pool()

asyncio.run(main())
PY
