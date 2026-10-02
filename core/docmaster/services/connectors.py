"""External connector state (dm-bridge) — list, patch, test, sync.

Connector configuration JSON is AES-256-GCM encrypted as a single blob in
``dm_vault.connector_configs.config_json``. The actual polling daemons live in
dm-bridge; this service owns the persisted state and the API surface.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

from .. import db
from ..errors import DMError
from ..logging_setup import get_logger
from ..vault_crypto import decrypt_value, encrypt_value
from . import audit

_log = get_logger("docmaster.connectors")

_SECRET_KEYS = {"token", "client_secret", "password", "api_key", "refresh_token"}


def _iso(dt: Any) -> Optional[str]:
    return dt.astimezone(timezone.utc).isoformat() if dt is not None else None


def _decode_config(blob: Optional[str]) -> dict[str, Any]:
    if not blob or blob == "{}":
        return {}
    try:
        return json.loads(decrypt_value(blob))
    except DMError:
        return {}
    except (ValueError, json.JSONDecodeError):
        return {}


def _mask(config: dict[str, Any]) -> dict[str, Any]:
    masked = {}
    for k, v in config.items():
        masked[k] = "••••••••" if (k in _SECRET_KEYS and v) else v
    return masked


async def list_connectors() -> list[dict[str, Any]]:
    rows = await db.fetch(
        """
        SELECT connector_name, is_enabled, config_json, last_sync_at,
               last_sync_status, last_error, updated_at
        FROM dm_vault.connector_configs
        ORDER BY connector_name
        """
    )
    return [
        {
            "connector_name": r["connector_name"],
            "is_enabled": r["is_enabled"],
            "config": _mask(_decode_config(r["config_json"])),
            "last_sync_at": _iso(r["last_sync_at"]),
            "last_sync_status": r["last_sync_status"],
            "last_error": r["last_error"],
            "updated_at": _iso(r["updated_at"]),
        }
        for r in rows
    ]


async def _get_raw(name: str) -> Any:
    row = await db.fetchrow(
        "SELECT * FROM dm_vault.connector_configs WHERE connector_name = $1", name
    )
    if row is None:
        raise DMError("DM_4021", detail=f"connector {name} not found")
    return row


async def patch_connector(
    name: str,
    *,
    is_enabled: Optional[bool],
    config: Optional[dict[str, Any]],
    operator_id: Optional[str],
) -> dict[str, Any]:
    row = await _get_raw(name)
    current = _decode_config(row["config_json"])

    if config is not None:
        # Merge, preserving existing secret values when the client sends the
        # mask placeholder back unchanged.
        for k, v in config.items():
            if k in _SECRET_KEYS and v == "••••••••":
                continue
            current[k] = v

    new_blob = encrypt_value(json.dumps(current)) if current else "{}"
    enabled = row["is_enabled"] if is_enabled is None else is_enabled

    await db.execute(
        """
        UPDATE dm_vault.connector_configs
        SET is_enabled = $2, config_json = $3, updated_at = NOW()
        WHERE connector_name = $1
        """,
        name,
        enabled,
        new_blob,
    )
    await audit.record_action(
        action="connector.update",
        resource_type="connector",
        resource_id=name,
        operator_id=operator_id,
        detail={"is_enabled": enabled},
    )
    return {"connector_name": name, "is_enabled": enabled, "config": _mask(current)}


async def test_connector(name: str) -> dict[str, Any]:
    """Connectivity probe. Each connector type has a lightweight check; for
    air-gapped builds the check validates configuration completeness rather
    than reaching out, so it never blocks on network."""
    row = await _get_raw(name)
    config = _decode_config(row["config_json"])
    ok = True
    message = "configuration present"
    required: dict[str, list[str]] = {
        "google_drive": ["token"],
        "onedrive": ["token"],
        "dropbox": ["token"],
        "sftp": ["host", "username"],
        "email_ingest": ["host"],
        "webhook_outbound": ["url"],
        "claude_api": ["api_key"],
    }
    missing = [k for k in required.get(name, []) if not config.get(k)]
    if missing:
        ok = False
        message = f"missing required config: {', '.join(missing)}"

    status = "ok" if ok else "error"
    await db.execute(
        """
        UPDATE dm_vault.connector_configs
        SET last_sync_status = $2, last_error = $3
        WHERE connector_name = $1
        """,
        name,
        status,
        None if ok else message,
    )
    return {"connector_name": name, "ok": ok, "message": message}


async def sync_connector(name: str, operator_id: Optional[str]) -> dict[str, Any]:
    row = await _get_raw(name)
    if not row["is_enabled"]:
        raise DMError("DM_5007", detail=f"connector {name} is disabled")
    await db.execute(
        """
        UPDATE dm_vault.connector_configs
        SET last_sync_at = NOW(), last_sync_status = 'queued'
        WHERE connector_name = $1
        """,
        name,
    )
    await audit.record_action(
        action="connector.sync",
        resource_type="connector",
        resource_id=name,
        operator_id=operator_id,
    )
    _log.info("connector_sync_requested", connector=name)
    return {"connector_name": name, "status": "sync queued"}
