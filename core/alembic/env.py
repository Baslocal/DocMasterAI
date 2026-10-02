"""Alembic migration environment for DocMaster.

The connection URL is taken from docmaster.config (DM_DB_* env vars), using the
synchronous psycopg2 driver. Migrations create/alter only the app-owned schemas
(dm_core, dm_flux, dm_sentinel, and the v1.1 insights schemas). The privileged
dm_vault schema is owned and created by the superuser init SQL, not here.
"""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Make the docmaster package importable when alembic runs from core/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docmaster.config import get_config  # noqa: E402

alembic_config = context.config

if alembic_config.config_file_name is not None:
    try:
        fileConfig(alembic_config.config_file_name)
    except Exception:
        pass

alembic_config.set_main_option("sqlalchemy.url", get_config().db_sync_dsn)

target_metadata = None  # raw-SQL migrations; no ORM metadata


def run_migrations_offline() -> None:
    url = alembic_config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        alembic_config.get_section(alembic_config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
