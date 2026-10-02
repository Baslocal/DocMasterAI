"""Read/write access to ``dm_vault.system_config``.

Encrypted values (``is_encrypted = TRUE``) are AES-256-GCM encrypted/decrypted
transparently here. The API read path masks secrets; internal callers (worker,
connectors, license engine) use :func:`get_value` to obtain plaintext.
"""

from __future__ import annotations

from typing import Any, Optional

from .. import db
from ..vault_crypto import decrypt_value, encrypt_value
from ..logging_setup import get_logger

_log = get_logger("docmaster.config_store")

_MASK = "••••••••"


async def get_all(*, mask_secrets: bool = True) -> list[dict[str, Any]]:
    rows = await db.fetch(
        """
        SELECT key, value, is_encrypted, description, updated_at
        FROM dm_vault.system_config
        ORDER BY key
        """
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        value = r["value"]
        if r["is_encrypted"]:
            if mask_secrets:
                value = _MASK if value else ""
            else:
                value = _safe_decrypt(r["key"], value)
        out.append(
            {
                "key": r["key"],
                "value": value,
                "is_encrypted": r["is_encrypted"],
                "description": r["description"],
                "updated_at": _iso(r["updated_at"]),
            }
        )
    return out


async def get_map(*, decrypt: bool = False) -> dict[str, str]:
    """Return a flat {key: value} map. When ``decrypt`` is True, encrypted
    values are returned as plaintext (internal callers only)."""
    rows = await db.fetch(
        "SELECT key, value, is_encrypted FROM dm_vault.system_config"
    )
    result: dict[str, str] = {}
    for r in rows:
        if r["is_encrypted"] and decrypt:
            result[r["key"]] = _safe_decrypt(r["key"], r["value"])
        elif r["is_encrypted"]:
            result[r["key"]] = _MASK if r["value"] else ""
        else:
            result[r["key"]] = r["value"]
    return result


async def get_value(key: str, default: Optional[str] = None) -> Optional[str]:
    row = await db.fetchrow(
        "SELECT value, is_encrypted FROM dm_vault.system_config WHERE key = $1", key
    )
    if row is None:
        return default
    if row["is_encrypted"]:
        return _safe_decrypt(key, row["value"])
    return row["value"]


async def get_int(key: str, default: int) -> int:
    val = await get_value(key)
    try:
        return int(val) if val not in (None, "") else default
    except (TypeError, ValueError):
        return default


async def get_float(key: str, default: float) -> float:
    val = await get_value(key)
    try:
        return float(val) if val not in (None, "") else default
    except (TypeError, ValueError):
        return default


async def get_bool(key: str, default: bool) -> bool:
    val = await get_value(key)
    if val is None or val == "":
        return default
    return str(val).strip().lower() in {"1", "true", "yes", "on"}


async def set_values(values: dict[str, Any], operator_id: Optional[str]) -> list[str]:
    """Update one or more config values. Encrypts keys whose row is marked
    encrypted. Returns the list of keys actually updated."""
    updated: list[str] = []
    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            for key, raw in values.items():
                row = await conn.fetchrow(
                    "SELECT is_encrypted FROM dm_vault.system_config WHERE key = $1",
                    key,
                )
                if row is None:
                    # Unknown keys are ignored rather than silently creating
                    # unmanaged settings (RULE 6 discipline for config too).
                    _log.warning("config_unknown_key", key=key)
                    continue
                str_val = "" if raw is None else str(raw)
                stored = encrypt_value(str_val) if row["is_encrypted"] else str_val
                await conn.execute(
                    """
                    UPDATE dm_vault.system_config
                    SET value = $2, updated_at = NOW(), updated_by = $3
                    WHERE key = $1
                    """,
                    key,
                    stored,
                    operator_id,
                )
                updated.append(key)
    return updated


async def is_setup_complete() -> bool:
    return await get_bool("setup_complete", False)


def _safe_decrypt(key: str, token: Optional[str]) -> str:
    if not token:
        return ""
    try:
        return decrypt_value(token)
    except Exception as exc:  # degraded vault must not crash the whole app
        _log.error("config_decrypt_failed", key=key, error=str(exc))
        return ""


def _iso(dt: Any) -> Optional[str]:
    return dt.isoformat() if dt is not None else None
