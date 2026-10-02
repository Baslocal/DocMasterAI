#!/usr/bin/env bash
# DocMaster — nightly encrypted DB backup (Phase 2 Track 5).
# pg_dump → GPG symmetric encryption with a hardware-derived passphrase →
# /opt/docmaster/backups/daily/. Retains backup_retention_days. Ends
# gracefully; logs to the DocMaster log dir.
set -uo pipefail

DM_BASE="${DM_BASE_DIR:-/opt/docmaster}"
ENV_FILE="${DM_ENV_FILE:-$DM_BASE/vault/.env}"
BACKUP_DIR="$DM_BASE/backups/daily"
LOG="$DM_BASE/logs/dm-backup.log"
mkdir -p "$BACKUP_DIR" "$(dirname "$LOG")" 2>/dev/null || true

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) [dm-backup] $*" | tee -a "$LOG"; }

if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    set -a; . "$ENV_FILE"; set +a
fi

DB_NAME="${DM_DB_NAME:-dm_vault}"
DB_USER="${DM_DB_USER:-dm_app}"
DB_HOST="${DM_DB_HOST:-127.0.0.1}"
DB_PORT="${DM_DB_PORT:-5432}"
RETENTION="${DM_BACKUP_RETENTION_DAYS:-7}"
STAMP="$(date -u +%Y%m%d_%H%M%S)"
DUMP="$BACKUP_DIR/dm_vault_${STAMP}.sql"
ENC="$DUMP.gpg"

# Passphrase: hardware-derived material + a fixed app component (same approach
# as the vault, different purpose). Falls back to DM_VAULT_KEY in dev/compose.
derive_passphrase() {
    if [ -n "${DM_VAULT_KEY:-}" ]; then
        echo "$DM_VAULT_KEY"
        return
    fi
    local cpu board mid
    cpu="$(dmidecode -s processor-id 2>/dev/null || true)"
    board="$(dmidecode -s system-uuid 2>/dev/null || true)"
    mid="$(cat /etc/machine-id 2>/dev/null || true)"
    printf '%s|%s|%s|docmaster-backup-v1' "$cpu" "$board" "$mid" | sha256sum | cut -d' ' -f1
}

log "starting pg_dump of ${DB_NAME}"
if PGPASSWORD="${DM_DB_PASSWORD:-}" pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" "$DB_NAME" > "$DUMP" 2>>"$LOG"; then
    PASSPHRASE="$(derive_passphrase)"
    if command -v gpg >/dev/null 2>&1; then
        if echo "$PASSPHRASE" | gpg --batch --yes --passphrase-fd 0 --symmetric \
              --cipher-algo AES256 -o "$ENC" "$DUMP" 2>>"$LOG"; then
            rm -f "$DUMP"
            log "encrypted backup written: $ENC"
        else
            log "WARNING: gpg encryption failed; keeping plaintext dump (restrict perms)"
            chmod 600 "$DUMP" 2>/dev/null || true
        fi
    else
        log "WARNING: gpg not installed; keeping plaintext dump (restrict perms)"
        chmod 600 "$DUMP" 2>/dev/null || true
    fi
    # Retention sweep.
    find "$BACKUP_DIR" -type f -name 'dm_vault_*.sql*' -mtime "+${RETENTION}" -delete 2>/dev/null || true
    log "backup complete; retention ${RETENTION} day(s)"
else
    log "ERROR: pg_dump failed"
fi
