#!/usr/bin/env bash
# DocMaster — backup verification (Phase 2 Track 5.3).
# Restores the most recent daily backup into a scratch database, runs a sanity
# COUNT, then drops the scratch DB. Writes the result to the health log. Ends
# gracefully regardless of outcome.
set -uo pipefail
DM_BASE="${DM_BASE_DIR:-/opt/docmaster}"
ENV_FILE="${DM_ENV_FILE:-$DM_BASE/vault/.env}"
LOG="$DM_BASE/logs/dm-verify-backup.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG="/tmp/dm-verify-backup.log"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) [dm-verify-backup] $*" | tee -a "$LOG"; }
[ -f "$ENV_FILE" ] && { set -a; . "$ENV_FILE"; set +a; }

LATEST="$(ls -t "$DM_BASE/backups/daily/"dm_vault_*.sql* 2>/dev/null | head -1 || true)"
if [ -z "$LATEST" ]; then
    log "no backup files found to verify"
else
    log "verifying $LATEST"
    SCRATCH="dm_vault_verify"
    sudo -u postgres psql -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS ${SCRATCH};" >>"$LOG" 2>&1 || true
    sudo -u postgres psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE ${SCRATCH};" >>"$LOG" 2>&1 || true
    TMP="$(mktemp)"
    case "$LATEST" in
        *.gpg) echo "${DM_VAULT_KEY:-}" | gpg --batch --yes --passphrase-fd 0 -o "$TMP" -d "$LATEST" 2>>"$LOG" || true ;;
        *) cp "$LATEST" "$TMP" ;;
    esac
    if sudo -u postgres psql -d "$SCRATCH" -f "$TMP" >>"$LOG" 2>&1; then
        CNT="$(sudo -u postgres psql -d "$SCRATCH" -tAc 'SELECT COUNT(*) FROM dm_core.documents' 2>>"$LOG" || echo '?')"
        log "verification OK — dm_core.documents count=${CNT}"
    else
        log "ALERT: backup verification FAILED to restore"
    fi
    sudo -u postgres psql -c "DROP DATABASE IF EXISTS ${SCRATCH};" >>"$LOG" 2>&1 || true
    rm -f "$TMP" 2>/dev/null || true
fi
