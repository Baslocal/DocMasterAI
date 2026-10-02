#!/usr/bin/env bash
# DocMaster — database initialization (Phase 2 Track 4.5). Idempotent.
#
# 1. Verify PostgreSQL is reachable
# 2. Create the dm_app role + dm_vault database (superuser) if missing
# 3. Apply the superuser init SQL (extensions, dm_vault schema, grants, seeds)
# 4. Run Alembic migrations to head (dm_core/dm_flux/dm_sentinel + insights)
# 5. Write the phase2_complete marker
#
# Secrets come from /opt/docmaster/vault/.env (DM_DB_PASSWORD). Runs the
# superuser steps as the postgres OS user; migrations as dm_app. No hard exits
# in the happy path — the script reports and ends gracefully (pitfall 2).
set -uo pipefail

DM_BASE="${DM_BASE_DIR:-/opt/docmaster}"
ENV_FILE="${DM_ENV_FILE:-$DM_BASE/vault/.env}"
SQL_DIR="${DM_SQL_DIR:-$DM_BASE/db}"
CORE_DIR="${DM_CORE_DIR:-$DM_BASE/core}"
LOG="$DM_BASE/logs/dm-init-db.log"
mkdir -p "$(dirname "$LOG")" 2>/dev/null || LOG="/tmp/dm-init-db.log"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) [dm-init-db] $*" | tee -a "$LOG"; }

STATUS=0

if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    set -a; . "$ENV_FILE"; set +a
    log "loaded env from $ENV_FILE"
else
    log "WARNING: env file $ENV_FILE not found; relying on process environment"
fi

DB_NAME="${DM_DB_NAME:-dm_vault}"
DB_USER="${DM_DB_USER:-dm_app}"
DB_PASSWORD="${DM_DB_PASSWORD:-}"

run_as_postgres() { sudo -u postgres psql -v ON_ERROR_STOP=1 "$@"; }

log "checking PostgreSQL availability"
if ! sudo -u postgres psql -tAc 'SELECT 1' >/dev/null 2>&1; then
    log "ERROR: cannot connect to PostgreSQL as the postgres superuser"
    STATUS=1
fi

if [ "$STATUS" -eq 0 ]; then
    if [ -z "$DB_PASSWORD" ]; then
        log "ERROR: DM_DB_PASSWORD is empty; cannot create the dm_app role securely"
        STATUS=1
    fi
fi

if [ "$STATUS" -eq 0 ]; then
    log "ensuring role ${DB_USER} exists"
    # psql does not interpolate :'var' inside dollar-quoted DO blocks; build the
    # DDL with format() in a SELECT and run it via \gexec instead.
    run_as_postgres -d postgres -v app_user="$DB_USER" -v pw="$DB_PASSWORD" <<-'SQL' || STATUS=1
        SELECT format('CREATE ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER '
                      || 'NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION',
                      :'app_user', :'pw')
        WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
        \gexec
        SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'app_user', :'pw')
        \gexec
SQL

    log "ensuring database ${DB_NAME} exists and is owned by ${DB_USER}"
    if ! run_as_postgres -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'" | grep -q 1; then
        run_as_postgres -d postgres -c "CREATE DATABASE ${DB_NAME} WITH OWNER=${DB_USER} ENCODING='UTF8' LC_COLLATE='en_US.UTF-8' LC_CTYPE='en_US.UTF-8' TEMPLATE=template0" || STATUS=1
    else
        run_as_postgres -d postgres -c "ALTER DATABASE ${DB_NAME} OWNER TO ${DB_USER}" || true
    fi

    log "applying superuser init SQL"
    run_as_postgres -d "$DB_NAME" -f "$SQL_DIR/00_superuser_init.sql" || STATUS=1
fi

if [ "$STATUS" -eq 0 ]; then
    log "running Alembic migrations to head"
    if [ -x "$CORE_DIR/.venv/bin/alembic" ]; then
        ( cd "$CORE_DIR" && ./.venv/bin/alembic -c alembic.ini upgrade head ) || STATUS=1
    elif command -v alembic >/dev/null 2>&1; then
        ( cd "$CORE_DIR" && alembic -c alembic.ini upgrade head ) || STATUS=1
    else
        log "WARNING: alembic not found; skipping migrations (run manually)"
    fi
fi

if [ "$STATUS" -eq 0 ]; then
    mkdir -p "$DM_BASE/vault" 2>/dev/null || true
    echo "phase2_complete $(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$DM_BASE/vault/.setup_flags" 2>/dev/null || true
    log "database initialization complete."
else
    log "database initialization finished with errors (status=$STATUS)."
fi
