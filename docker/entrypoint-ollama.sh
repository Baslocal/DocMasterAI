#!/usr/bin/env bash
# DocMaster — Ollama model puller (Docker Compose "llm" profile sidecar).
#
# Idempotent: waits for the ollama service, then pulls each model in
# DM_OLLAMA_MODELS only when it is not already present. Uses the ollama CLI
# exclusively (targets OLLAMA_HOST), so it needs no curl. Follows the house
# rules for provisioner scripts: no `set -e`, no premature exit, a STATUS
# accumulator and a graceful end; logs to /tmp (the only writable path here).
set -uo pipefail

OLLAMA_HOST="${OLLAMA_HOST:-ollama:11434}"
export OLLAMA_HOST
MODELS="${DM_OLLAMA_MODELS:-llama3.1:8b-q4_K_M nomic-embed-text qwen2.5-vl:7b}"
LOG="/tmp/dm-ollama-pull.log"
STATUS="ok"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }

log "DocMaster model provisioning starting (host=${OLLAMA_HOST})"
log "models: ${MODELS}"

# Wait for the server to answer `ollama list`.
READY=0
for _ in $(seq 1 60); do
    if ollama list >/dev/null 2>&1; then
        READY=1
        log "ollama server reachable"
        break
    fi
    sleep 3
done

if [ "$READY" -ne 1 ]; then
    log "WARN: ollama server not reachable; skipping pulls (pipeline will degrade gracefully)"
    STATUS="unreachable"
else
    PRESENT="$(ollama list 2>/dev/null || true)"
    for m in $MODELS; do
        if printf '%s\n' "$PRESENT" | grep -q -- "$m"; then
            log "already present: $m"
        else
            log "pulling: $m (this can take a while on first run)"
            if ollama pull "$m" >>"$LOG" 2>&1; then
                log "pulled: $m"
            else
                log "WARN: pull failed for $m (model will be unavailable; pipeline degrades)"
                STATUS="degraded"
            fi
        fi
    done
fi

log "DocMaster model provisioning finished (status=${STATUS})"
