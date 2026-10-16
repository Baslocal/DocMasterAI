#!/usr/bin/env bash
# DocMaster — one-click cross-platform bootstrap (Docker path, Linux/macOS).
#
# The pure-Docker path is the universal cross-platform spine: it stands up the
# whole appliance with one command on any host that has Docker + Compose v2.
# Generates throwaway dev secrets into .env (never a static DM_VAULT_KEY on real
# hardware — that is the installer's job), starts the stack, waits for health,
# and prints the URL. Set DM_WITH_LLM=1 to also start the local Ollama runtime
# and pull models (multi-GB; breaks the air-gap — opt-in only).
#
# House rules: `set -uo pipefail` (NOT -e), a STATUS accumulator, NO premature
# exit — always ends with a graceful summary; logs to /tmp.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
LOG="/tmp/docmaster-bootstrap.log"
PORT="${DM_APP_PORT:-8080}"
WITH_LLM="${DM_WITH_LLM:-0}"
STATUS="ok"
COMPOSE=""

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" | tee -a "$LOG"; }

log "DocMaster bootstrap starting (root=${ROOT})"

if ! command -v docker >/dev/null 2>&1; then
    log "ERROR: docker not found. Install Docker Desktop/Engine: https://docs.docker.com/get-docker/"
    STATUS="no_docker"
elif docker compose version >/dev/null 2>&1; then
    COMPOSE="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE="docker-compose"
else
    log "ERROR: Docker Compose v2 not found (need 'docker compose')."
    STATUS="no_compose"
fi

if [ "$STATUS" = "ok" ]; then
    cd "$ROOT" || STATUS="no_root"
fi

if [ "$STATUS" = "ok" ]; then
    if [ ! -f .env ]; then
        log "generating .env with random dev secrets"
        _hex() { openssl rand -hex 16 2>/dev/null || head -c16 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
        _b64() { openssl rand -base64 32 2>/dev/null | tr -d '\n' || head -c32 /dev/urandom | base64 | tr -d '\n'; }
        {
            echo "DM_DB_PASSWORD=$(_hex)"
            echo "DM_REDIS_PASSWORD=$(_hex)"
            echo "POSTGRES_SUPERUSER_PASSWORD=$(_hex)"
            echo "DM_VAULT_KEY=$(_b64)"
        } >.env
        log ".env written (dev secrets)"
    else
        log ".env already present; leaving it untouched"
    fi

    PROFILE=""
    [ "$WITH_LLM" = "1" ] && PROFILE="--profile llm"
    log "starting stack: ${COMPOSE} ${PROFILE} up -d --build"
    if $COMPOSE $PROFILE up -d --build >>"$LOG" 2>&1; then
        log "containers started; waiting for health at http://localhost:${PORT}/dm/sentinel/health"
        OK=0
        for _ in $(seq 1 60); do
            CODE="$(curl -fsS -o /dev/null -w '%{http_code}' "http://localhost:${PORT}/dm/sentinel/health" 2>/dev/null || true)"
            if [ "$CODE" = "200" ]; then OK=1; break; fi
            sleep 3
        done
        if [ "$OK" = "1" ]; then
            log "DocMaster is up → http://localhost:${PORT}"
        else
            log "WARN: health not green yet; check: ${COMPOSE} logs -f core"
            STATUS="unhealthy"
        fi
    else
        log "ERROR: compose up failed; see ${LOG}"
        STATUS="compose_failed"
    fi
fi

echo ""
echo "============================================================"
echo " DocMaster bootstrap: ${STATUS}"
echo "   UI / API : http://localhost:${PORT}"
echo "   Log      : ${LOG}"
echo "   Models   : re-run with DM_WITH_LLM=1 (or 'make models') to fetch local models"
echo "   Secrets  : .env holds DEV secrets — use deploy/install/dm-install.sh for production"
echo "============================================================"
log "bootstrap finished (status=${STATUS})"
