"""Append-only audit log and per-document event timeline writers.

``dm_flux.audit_log`` is immutable — only INSERTs, never UPDATE/DELETE
(Security Model, Section 7). ``dm_core.document_events`` powers the UI
Ingested → OCR → Extracted → Reviewed timeline.
"""

from __future__ import annotations

from typing import Any, Optional

from .. import db
from ..logging_setup import get_logger

_log = get_logger("docmaster.audit")


async def record_action(
    *,
    action: str,
    resource_type: str,
    resource_id: Optional[str] = None,
    operator_id: Optional[str] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    detail: Optional[dict[str, Any]] = None,
) -> None:
    """Write an immutable audit record. Never raises into the caller — audit
    failure is logged but must not abort the user-facing action."""
    try:
        await db.execute(
            """
            INSERT INTO dm_flux.audit_log
                (action, resource_type, resource_id, operator_id,
                 ip_address, user_agent, detail_json)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            action,
            resource_type,
            resource_id,
            operator_id,
            ip_address,
            user_agent,
            detail or {},
        )
    except Exception as exc:  # audit must be best-effort, never fatal
        _log.error("audit_write_failed", action=action, error=str(exc))


async def record_event(
    *,
    document_id: str,
    event_type: str,
    duration_ms: Optional[int] = None,
    detail: Optional[str] = None,
    operator_id: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    conn: Any = None,
) -> None:
    """Insert a document timeline event. May participate in a caller's
    transaction when ``conn`` is supplied (used by the worker's atomic write)."""
    query = """
        INSERT INTO dm_core.document_events
            (document_id, event_type, duration_ms, detail, operator_id, metadata_json)
        VALUES ($1, $2, $3, $4, $5, $6)
    """
    args = (
        document_id,
        event_type,
        duration_ms,
        detail,
        operator_id,
        metadata or {},
    )
    if conn is not None:
        await conn.execute(query, *args)
    else:
        await db.execute(query, *args)
