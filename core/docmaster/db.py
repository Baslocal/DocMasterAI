"""Async PostgreSQL access layer (asyncpg connection pool).

The pool is created once at application startup and shared across all request
handlers and the worker. Parameters follow Phase 2 Track 3.3:
    min_size=2, max_size=10, command_timeout=30,
    max_inactive_connection_lifetime=300.

All columns and responses are UTC (STRICT RULE 11). JSONB columns are encoded
and decoded as Python objects automatically via a codec registered on each
connection.
"""

from __future__ import annotations

import json
from typing import Any, Optional

import asyncpg

from .config import Config, get_config
from .errors import DMError
from .logging_setup import get_logger

_log = get_logger("docmaster.db")

_pool: Optional[asyncpg.Pool] = None


async def _init_connection(conn: asyncpg.Connection) -> None:
    # Transparent JSON/JSONB <-> dict codec.
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )
    await conn.set_type_codec(
        "json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


async def create_pool(cfg: Config | None = None) -> asyncpg.Pool:
    """Create (idempotently) and return the global connection pool."""
    global _pool
    if _pool is not None:
        return _pool
    cfg = cfg or get_config()
    try:
        _pool = await asyncpg.create_pool(
            **cfg.db_connect_kwargs(),
            min_size=cfg.db_pool_min,
            max_size=cfg.db_pool_max,
            max_inactive_connection_lifetime=300,
            command_timeout=cfg.db_command_timeout,
            init=_init_connection,
        )
    except (OSError, asyncpg.PostgresError) as exc:
        raise DMError("DM_5002", detail=f"pool create failed: {exc}")
    _log.info(
        "db_pool_created",
        host=cfg.db_host,
        db=cfg.db_name,
        min=cfg.db_pool_min,
        max=cfg.db_pool_max,
    )
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
        _log.info("db_pool_closed")


def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise DMError("DM_5002", detail="connection pool not initialized")
    return _pool


# --- Thin query helpers ----------------------------------------------------
async def fetch(query: str, *args: Any) -> list[asyncpg.Record]:
    try:
        async with get_pool().acquire() as conn:
            return await conn.fetch(query, *args)
    except asyncpg.PostgresError as exc:
        raise DMError("DM_5002", detail=f"fetch failed: {exc}")


async def fetchrow(query: str, *args: Any) -> Optional[asyncpg.Record]:
    try:
        async with get_pool().acquire() as conn:
            return await conn.fetchrow(query, *args)
    except asyncpg.PostgresError as exc:
        raise DMError("DM_5002", detail=f"fetchrow failed: {exc}")


async def fetchval(query: str, *args: Any) -> Any:
    try:
        async with get_pool().acquire() as conn:
            return await conn.fetchval(query, *args)
    except asyncpg.PostgresError as exc:
        raise DMError("DM_5002", detail=f"fetchval failed: {exc}")


async def execute(query: str, *args: Any) -> str:
    try:
        async with get_pool().acquire() as conn:
            return await conn.execute(query, *args)
    except asyncpg.PostgresError as exc:
        raise DMError("DM_5002", detail=f"execute failed: {exc}")


async def ping() -> bool:
    """Lightweight connectivity + latency probe for the health endpoint."""
    val = await fetchval("SELECT 1")
    return val == 1
