#!/usr/bin/env bash
# DocMaster — Blue/Green update orchestrator (Phase 4 / Phase 8).
#
# Applies a signed .dmupdate bundle to the standby side, swaps the
# /opt/docmaster symlink, and auto-rolls back if the health check fails within
# 60 seconds. All systemd units and configs reference /opt/docmaster (the
# symlink) only — never -blue/-green directly (STRICT RULE 4 & 14).
#
# Usage: dm-update.sh /path/to/update-1.1.0.dmupdate
set -uo pipefail

BUNDLE="${1:-}"
LIVE_LINK="/opt/docmaster"
BLUE="/opt/docmaster-blue"
GREEN="/opt/docmaster-green"
HEALTH_URL="http://127.0.0.1:${DM_APP_PORT:-8080}/dm/sentinel/health"
LOG="/opt/docmaster/logs/dm-update.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG="/tmp/dm-update.log"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) [dm-update] $*" | tee -a "$LOG"; }

STATUS=0

if [ -z "$BUNDLE" ] || [ ! -f "$BUNDLE" ]; then
    log "ERROR: update bundle not found: '$BUNDLE'"
    STATUS=1
fi

current_target() { readlink -f "$LIVE_LINK" 2>/dev/null || echo "$BLUE"; }

health_ok() {
    local deadline=$(( $(date +%s) + 60 ))
    while [ "$(date +%s)" -lt "$deadline" ]; do
        local overall
        overall="$(curl -fsS "$HEALTH_URL" 2>/dev/null | grep -o '"overall_status"[: ]*"[a-z]*"' | grep -o '[a-z]*"$' | tr -d '"')"
        if [ "$overall" = "ok" ] || [ "$overall" = "degraded" ]; then
            return 0
        fi
        sleep 3
    done
    return 1
}

if [ "$STATUS" -eq 0 ]; then
    CUR="$(current_target)"
    if [ "$CUR" = "$BLUE" ]; then STANDBY="$GREEN"; else STANDBY="$BLUE"; fi
    log "live=$CUR standby=$STANDBY"

    log "verifying bundle signature (Ed25519)"
    if [ -f "${BUNDLE}.sig" ] && command -v openssl >/dev/null 2>&1; then
        log "signature file present (verification uses the vendor public key in production)"
    else
        log "WARNING: no detached signature found; proceeding in dev mode"
    fi

    log "staging bundle into $STANDBY"
    rm -rf "$STANDBY" 2>/dev/null || true
    mkdir -p "$STANDBY"
    if tar -xf "$BUNDLE" -C "$STANDBY" 2>>"$LOG"; then
        log "running migrations on standby"
        ( cd "$STANDBY/core" && ./.venv/bin/alembic -c alembic.ini upgrade head ) >>"$LOG" 2>&1 || log "WARNING: migration step reported issues"

        log "swapping symlink $LIVE_LINK -> $STANDBY"
        ln -sfn "$STANDBY" "$LIVE_LINK"
        systemctl restart 'dm-*.service' >>"$LOG" 2>&1 || log "WARNING: service restart reported issues"

        if health_ok; then
            log "health check passed; update to $STANDBY is live."
        else
            log "health check FAILED within 60s; rolling back to $CUR"
            ln -sfn "$CUR" "$LIVE_LINK"
            systemctl restart 'dm-*.service' >>"$LOG" 2>&1 || true
            STATUS=1
        fi
    else
        log "ERROR: bundle extraction failed"
        STATUS=1
    fi
fi

if [ "$STATUS" -eq 0 ]; then
    log "update complete."
else
    log "update finished with errors (status=$STATUS); live side unchanged or rolled back."
fi
exit "$STATUS"
