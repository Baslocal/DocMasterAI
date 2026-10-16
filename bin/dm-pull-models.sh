#!/usr/bin/env bash
# DocMaster — bare-host Ollama model puller (Phase 1 / provisioning).
#
# Idempotent: ensures the Ollama runtime is reachable, then pulls each model in
# DM_OLLAMA_MODELS only when absent. Vendored-binary friendly (prefers
# /opt/docmaster/bin/ollama, falls back to PATH). Follows the DocMaster shell
# conventions: `set -uo pipefail` (NOT -e), a STATUS accumulator, NO premature
# exit (exit 0/1) — it always ends with a graceful summary — and logs to
# /opt/docmaster/logs with a /tmp fallback.
set -uo pipefail

OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11434}"
export OLLAMA_HOST
MODELS="${DM_OLLAMA_MODELS:-llama3.1:8b-q4_K_M nomic-embed-text qwen2.5-vl:7b}"
TIMEOUT="${1:-180}"

LOG="/opt/docmaster/logs/dm-pull-models.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG="/tmp/dm-pull-models.log"
STATUS="ok"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }

# Resolve the ollama binary (vendored first, then PATH).
OLLAMA_BIN="/opt/docmaster/bin/ollama"
if [ ! -x "$OLLAMA_BIN" ]; then
    if command -v ollama >/dev/null 2>&1; then
        OLLAMA_BIN="$(command -v ollama)"
    else
        OLLAMA_BIN=""
    fi
fi

log "DocMaster model pull starting (host=${OLLAMA_HOST})"
log "models: ${MODELS}"

if [ -z "$OLLAMA_BIN" ]; then
    log "WARN: no ollama binary found (vendored or on PATH); nothing pulled. Local models unavailable — pipeline degrades gracefully."
    STATUS="no_binary"
else
    log "using ollama binary: ${OLLAMA_BIN}"
    DEADLINE=$(( $(date +%s) + TIMEOUT ))
    READY=0
    while [ "$(date +%s)" -lt "$DEADLINE" ]; do
        if "$OLLAMA_BIN" list >/dev/null 2>&1; then
            READY=1
            log "ollama runtime reachable"
            break
        fi
        sleep 3
    done

    if [ "$READY" -ne 1 ]; then
        log "WARN: ollama not reachable within ${TIMEOUT}s; skipping pulls"
        STATUS="unreachable"
    else
        PRESENT="$("$OLLAMA_BIN" list 2>/dev/null || true)"
        for m in $MODELS; do
            if printf '%s\n' "$PRESENT" | grep -q -- "$m"; then
                log "already present: $m"
            else
                log "pulling: $m"
                if "$OLLAMA_BIN" pull "$m" >>"$LOG" 2>&1; then
                    log "pulled: $m"
                else
                    log "WARN: pull failed for $m"
                    STATUS="degraded"
                fi
            fi
        done
    fi
fi

log "DocMaster model pull finished (status=${STATUS})"
