#!/usr/bin/env bash
# Runs inside the postgres container's docker-entrypoint-initdb.d on first init.
# Creates the dm_app role (password from DM_DB_PASSWORD), hands it ownership of
# the dm_vault database, then applies the superuser init SQL (extensions,
# privileged dm_vault schema, grants, seeds).
set -euo pipefail

: "${DM_DB_PASSWORD:?DM_DB_PASSWORD must be set}"
DB_NAME="${DM_DB_NAME:-dm_vault}"
APP_USER="${DM_DB_USER:-dm_app}"

echo "[postgres-init] creating role ${APP_USER} and granting ownership of ${DB_NAME}"
# NOTE: psql does not substitute :'var' inside dollar-quoted DO blocks, so we
# build the DDL with format() in a plain SELECT and run it via \gexec.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
     -v app_user="$APP_USER" -v pw="$DM_DB_PASSWORD" <<-'SQL'
    SELECT format('CREATE ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB '
                  || 'NOCREATEROLE NOINHERIT NOREPLICATION', :'app_user', :'pw')
    WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
    \gexec
    SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'app_user', :'pw')
    \gexec
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
     -c "ALTER DATABASE ${DB_NAME} OWNER TO ${APP_USER};"

echo "[postgres-init] applying superuser init SQL to ${DB_NAME}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$DB_NAME" \
     -f /opt/dm-init/00_superuser_init.sql

echo "[postgres-init] done."
