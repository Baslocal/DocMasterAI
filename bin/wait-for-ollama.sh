#!/usr/bin/env bash
# DocMaster — Ollama readiness gate (Phase 1, Track 4.3).
# Polls the Ollama health endpoint until HTTP 200 or a 120s timeout. Used as
# ExecStartPost in dm-mind.service so dependent services do not start before
# the LLM runtime is ready. Exits non-zero on timeout so systemd marks startup
# as failed (this is a gate, not a provisioner — a non-zero exit is intended).
set -uo pipefail

OLLAMA_URL="${OLLAMA_HOST:-127.0.0.1:11434}"
case "$OLLAMA_URL" in
    http*://*) BASE="$OLLAMA_URL" ;;
    *) BASE="http://${OLLAMA_URL}" ;;
esac

TIMEOUT="${1:-120}"
DEADLINE=$(( $(date +%s) + TIMEOUT ))
LOG="/opt/docmaster/logs/wait-for-ollama.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG="/tmp/wait-for-ollama.log"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }

log "waiting for Ollama at ${BASE}/api/tags (timeout ${TIMEOUT}s)"
RESULT=1
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
    CODE="$(curl -fsS -o /dev/null -w '%{http_code}' "${BASE}/api/tags" 2>/dev/null || true)"
    if [ "$CODE" = "200" ]; then
        log "Ollama is ready."
        RESULT=0
        break
    fi
    sleep 2
done

if [ "$RESULT" -ne 0 ]; then
    log "ERROR: Ollama did not become ready within ${TIMEOUT}s"
fi
exit "$RESULT"
