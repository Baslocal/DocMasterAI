"""Document ingestion — dedup, persistence and job enqueue.

Shared by the /dm/flux/push API route and the dm-flux filesystem/SMB/fax/email
watchers. Implements the atomic deduplication pattern (Phase 2 Track 2.4):
before enqueuing, a job for the same ``document_hash`` that is already
``queued``/``processing`` short-circuits and returns the existing job id.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .. import db
from ..config import get_config
from ..enums import INGEST_CHANNELS, JOB_PRIORITIES
from ..errors import DMError
from ..logging_setup import get_logger
from ..redis_client import push_job
from . import audit, config_store

_log = get_logger("docmaster.ingest")

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_filename(name: str) -> str:
    base = os.path.basename(name or "document")
    cleaned = _SAFE_NAME.sub("_", base).strip("._") or "document"
    return cleaned[:200]


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def ingest_bytes(
    *,
    content: bytes,
    original_name: str,
    mime_type: str,
    source_channel: str = "api",
    priority: str = "normal",
    instruction: Optional[str] = None,
    operator_id: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Ingest raw bytes. Returns {document_id, job_id, status, duplicate}."""
    if source_channel not in INGEST_CHANNELS:
        raise DMError("DM_4026", detail=f"invalid source_channel {source_channel}")
    if priority not in JOB_PRIORITIES:
        priority = "normal"

    max_mb = await config_store.get_int("max_upload_size_mb", 50)
    if len(content) > max_mb * 1024 * 1024:
        raise DMError("DM_4024", extra={"max_mb": max_mb})

    digest = hashlib.sha256(content).hexdigest()
    filename = sanitize_filename(original_name)
    cfg = get_config()

    # --- Atomic dedup + persistence ---------------------------------------
    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            existing = await conn.fetchrow(
                """
                SELECT j.id AS job_id, j.document_id, j.status
                FROM dm_flux.jobs j
                WHERE j.document_hash = $1 AND j.status IN ('queued', 'processing')
                ORDER BY j.created_at DESC
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                digest,
            )
            if existing is not None:
                _log.info("ingest_duplicate", hash=digest[:12], job_id=str(existing["job_id"]))
                return {
                    "document_id": str(existing["document_id"]),
                    "job_id": str(existing["job_id"]),
                    "status": existing["status"],
                    "duplicate": True,
                }

            # Existing completed document with same hash → reuse record.
            doc = await conn.fetchrow(
                "SELECT id, status FROM dm_core.documents WHERE hash_sha256 = $1",
                digest,
            )
            job_id = uuid.uuid4()
            if doc is not None:
                document_id = doc["id"]
            else:
                document_id = uuid.uuid4()
                # Store the original in the per-job tmp workspace; the worker
                # archives it under data/documents/ on completion.
                job_dir = Path(cfg.tmp_dir) / str(job_id)
                job_dir.mkdir(parents=True, exist_ok=True)
                ext = Path(filename).suffix or ".bin"
                stored_path = job_dir / f"original{ext}"
                stored_path.write_bytes(content)

                await conn.execute(
                    """
                    INSERT INTO dm_core.documents
                        (id, filename, original_name, hash_sha256, file_path,
                         file_size_bytes, mime_type, source_channel, status,
                         operator_id, ingested_at, queued_at, metadata_json)
                    VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'queued',$9,$10,$10,$11)
                    """,
                    document_id,
                    filename,
                    original_name,
                    digest,
                    str(stored_path),
                    len(content),
                    mime_type,
                    source_channel,
                    operator_id,
                    _now(),
                    metadata or {},
                )

            payload = {
                "job_id": str(job_id),
                "document_id": str(document_id),
                "document_hash": digest,
                "file_path": str(Path(cfg.tmp_dir) / str(job_id) / f"original{Path(filename).suffix or '.bin'}"),
                "original_name": original_name,
                "mime_type": mime_type,
                "priority": priority,
                "source_channel": source_channel,
                "instruction": instruction,
                "retry_count": 0,
                "max_retries": await config_store.get_int("max_retry_attempts", 3),
                "created_at": _now().isoformat(),
                "metadata": {
                    "fax_source_number": (metadata or {}).get("fax_source_number"),
                    "email_sender": (metadata or {}).get("email_sender"),
                    "drive_file_id": (metadata or {}).get("drive_file_id"),
                    "scanner_ip": (metadata or {}).get("scanner_ip"),
                },
            }

            await conn.execute(
                """
                INSERT INTO dm_flux.jobs
                    (id, document_id, document_hash, priority, status, source_channel,
                     instruction, max_retries, payload_json, created_at)
                VALUES ($1,$2,$3,$4,'queued',$5,$6,$7,$8,$9)
                """,
                job_id,
                document_id,
                digest,
                priority,
                source_channel,
                instruction,
                payload["max_retries"],
                payload,
                _now(),
            )

            await audit.record_event(
                document_id=str(document_id),
                event_type="ingested",
                detail=f"channel={source_channel}",
                operator_id=operator_id,
                conn=conn,
            )
            await audit.record_event(
                document_id=str(document_id), event_type="queued", conn=conn
            )

    # Enqueue on Redis after the DB transaction commits.
    await push_job(priority, json.dumps(payload))
    await audit.record_action(
        action="document.ingest",
        resource_type="document",
        resource_id=str(document_id),
        operator_id=operator_id,
        detail={"channel": source_channel, "priority": priority, "hash": digest},
    )
    _log.info(
        "ingest_queued",
        document_id=str(document_id),
        job_id=str(job_id),
        channel=source_channel,
        priority=priority,
    )
    return {
        "document_id": str(document_id),
        "job_id": str(job_id),
        "status": "queued",
        "duplicate": False,
    }
