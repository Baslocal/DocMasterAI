#!/usr/bin/env bash
# DocMaster — restore a GPG-encrypted DB backup (companion to dm-backup.sh).
# Usage: dm-restore.sh /opt/docmaster/backups/daily/dm_vault_YYYYMMDD_HHMMSS.sql.gpg
set -uo pipefail

BACKUP="${1:-}"
DM_BASE="${DM_BASE_DIR:-/opt/docmaster}"
ENV_FILE="${DM_ENV_FILE:-$DM_BASE/vault/.env}"
LOG="$DM_BASE/logs/dm-restore.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG="/tmp/dm-restore.log"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) [dm-restore] $*" | tee -a "$LOG"; }

if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    set -a; . "$ENV_FILE"; set +a
fi

STATUS=0
if [ -z "$BACKUP" ] || [ ! -f "$BACKUP" ]; then
    log "ERROR: backup file not found: '$BACKUP'"
    STATUS=1
fi

if [ "$STATUS" -eq 0 ]; then
    TMP="$(mktemp)"
    PASSPHRASE="${DM_VAULT_KEY:-$(printf '%s|%s|%s|docmaster-backup-v1' \
        "$(dmidecode -s processor-id 2>/dev/null)" \
        "$(dmidecode -s system-uuid 2>/dev/null)" \
        "$(cat /etc/machine-id 2>/dev/null)" | sha256sum | cut -d' ' -f1)}"

    case "$BACKUP" in
        *.gpg)
            if echo "$PASSPHRASE" | gpg --batch --yes --passphrase-fd 0 -o "$TMP" -d "$BACKUP" 2>>"$LOG"; then
                log "decrypted backup to temp file"
            else
                log "ERROR: decryption failed (wrong hardware/passphrase?)"
                STATUS=1
            fi
            ;;
        *) cp "$BACKUP" "$TMP" ;;
    esac

    if [ "$STATUS" -eq 0 ]; then
        log "restoring into ${DM_DB_NAME:-dm_vault} (this overwrites existing data)"
        if PGPASSWORD="${DM_DB_PASSWORD:-}" psql -h "${DM_DB_HOST:-127.0.0.1}" \
              -p "${DM_DB_PORT:-5432}" -U "${DM_DB_USER:-dm_app}" \
              -d "${DM_DB_NAME:-dm_vault}" -f "$TMP" >>"$LOG" 2>&1; then
            log "restore complete."
        else
            log "ERROR: restore reported issues (see log)."
            STATUS=1
        fi
    fi
    rm -f "$TMP" 2>/dev/null || true
fi

exit "$STATUS"
