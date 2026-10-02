#!/usr/bin/env bash
# DocMaster — IVFFlat vector index builder (Phase 2/3; pitfall 8).
# The IVFFlat index cannot be built on an empty table. This job (run by the
# sentinel maintenance cron) builds it once >= 3,900 embeddings exist, and
# recomputes `lists` as ~sqrt(row_count) when the corpus grows. Idempotent.
set -uo pipefail

DM_BASE="${DM_BASE_DIR:-/opt/docmaster}"
ENV_FILE="${DM_ENV_FILE:-$DM_BASE/vault/.env}"
LOG="$DM_BASE/logs/dm-vector-index.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG="/tmp/dm-vector-index.log"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) [dm-vector-index] $*" | tee -a "$LOG"; }

if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    set -a; . "$ENV_FILE"; set +a
fi

PSQL=(psql -v ON_ERROR_STOP=1 -tA -h "${DM_DB_HOST:-127.0.0.1}" -p "${DM_DB_PORT:-5432}" -U "${DM_DB_USER:-dm_app}" -d "${DM_DB_NAME:-dm_vault}")
export PGPASSWORD="${DM_DB_PASSWORD:-}"

COUNT="$(${PSQL[@]} -c 'SELECT COUNT(*) FROM dm_core.embeddings' 2>>"$LOG" || echo 0)"
COUNT="${COUNT:-0}"
log "embedding row count: ${COUNT}"

if [ "$COUNT" -lt 3900 ]; then
    log "below 3,900 rows; IVFFlat index not built yet (expected early in life)."
else
    LISTS=$(python3 -c "import math;print(max(100,int(math.sqrt(${COUNT}))))" 2>/dev/null || echo 100)
    log "building IVFFlat index with lists=${LISTS}"
    ${PSQL[@]} -c "DROP INDEX IF EXISTS dm_core.idx_embeddings_vector;" >>"$LOG" 2>&1 || true
    if ${PSQL[@]} -c "CREATE INDEX idx_embeddings_vector ON dm_core.embeddings USING ivfflat (embedding vector_cosine_ops) WITH (lists = ${LISTS});" >>"$LOG" 2>&1; then
        log "IVFFlat index built."
    else
        log "ERROR: index build failed (see log)."
    fi
fi
