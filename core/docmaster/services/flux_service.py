"""Queue inspection and job control (dm-flux API surface).

Redis holds the live queue; ``dm_flux.jobs`` is the durable record. This
service reconciles the two for the Queue UI (live table, retry, cancel).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

from .. import db
from ..enums import JOB_PRIORITIES
from ..errors import DMError
from ..logging_setup import get_logger
from ..redis_client import push_job, queue_depths
from . import audit

_log = get_logger("docmaster.flux")


def _iso(dt: Any) -> Optional[str]:
    return dt.astimezone(timezone.utc).isoformat() if dt is not None else None


def _job_row(r: Any) -> dict[str, Any]:
    return {
        "id": str(r["id"]),
        "document_id": str(r["document_id"]) if r["document_id"] else None,
        "document_hash": r["document_hash"],
        "original_name": r.get("original_name") if hasattr(r, "get") else r["original_name"],
        "priority": r["priority"],
        "status": r["status"],
        "source_channel": r["source_channel"],
        "worker_id": r["worker_id"],
        "retry_count": r["retry_count"],
        "max_retries": r["max_retries"],
        "created_at": _iso(r["created_at"]),
        "started_at": _iso(r["started_at"]),
        "completed_at": _iso(r["completed_at"]),
        "error_message": r["error_message"],
    }


async def queue_view(limit: int = 50) -> dict[str, Any]:
    depths = await queue_depths()
    rows = await db.fetch(
        """
        SELECT j.*, d.original_name, d.page_count
        FROM dm_flux.jobs j
        LEFT JOIN dm_core.documents d ON d.id = j.document_id
        WHERE j.status IN ('queued', 'processing', 'failed')
        ORDER BY
            CASE j.status WHEN 'processing' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,
            CASE j.priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
            j.created_at
        LIMIT $1
        """,
        limit,
    )
    jobs = []
    for r in rows:
        d = dict(r)
        jobs.append(
            {
                "id": str(d["id"]),
                "document_id": str(d["document_id"]) if d["document_id"] else None,
                "original_name": d.get("original_name"),
                "page_count": d.get("page_count"),
                "priority": d["priority"],
                "status": d["status"],
                "source_channel": d["source_channel"],
                "worker_id": d["worker_id"],
                "retry_count": d["retry_count"],
                "max_retries": d["max_retries"],
                "created_at": _iso(d["created_at"]),
                "started_at": _iso(d["started_at"]),
                "error_message": d["error_message"],
            }
        )
    return {"depths": depths, "jobs": jobs}


async def get_job(job_id: str) -> dict[str, Any]:
    row = await db.fetchrow(
        """
        SELECT j.*, d.original_name, d.page_count, d.status AS doc_status
        FROM dm_flux.jobs j
        LEFT JOIN dm_core.documents d ON d.id = j.document_id
        WHERE j.id = $1
        """,
        job_id,
    )
    if row is None:
        raise DMError("DM_4021", detail=f"job {job_id} not found")
    d = dict(row)
    out = {
        "id": str(d["id"]),
        "document_id": str(d["document_id"]) if d["document_id"] else None,
        "original_name": d.get("original_name"),
        "page_count": d.get("page_count"),
        "document_status": d.get("doc_status"),
        "priority": d["priority"],
        "status": d["status"],
        "source_channel": d["source_channel"],
        "worker_id": d["worker_id"],
        "retry_count": d["retry_count"],
        "max_retries": d["max_retries"],
        "created_at": _iso(d["created_at"]),
        "started_at": _iso(d["started_at"]),
        "completed_at": _iso(d["completed_at"]),
        "error_message": d["error_message"],
        "error_detail": d["error_detail"],
    }
    return out


async def retry_job(job_id: str, operator_id: Optional[str]) -> dict[str, Any]:
    row = await db.fetchrow(
        "SELECT * FROM dm_flux.jobs WHERE id = $1", job_id
    )
    if row is None:
        raise DMError("DM_4021")
    if row["status"] not in ("failed", "cancelled"):
        raise DMError("DM_4027", detail=f"cannot retry job in status {row['status']}")

    payload = dict(row["payload_json"] or {})
    payload["retry_count"] = 0
    priority = "high"  # manual re-queue is always high priority

    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                UPDATE dm_flux.jobs
                SET status = 'queued', retry_count = 0, error_message = NULL,
                    error_detail = NULL, worker_id = NULL, started_at = NULL,
                    completed_at = NULL, priority = $2
                WHERE id = $1
                """,
                job_id,
                priority,
            )
            if row["document_id"]:
                await conn.execute(
                    """
                    UPDATE dm_core.documents
                    SET status = 'queued', error_message = NULL, queued_at = NOW()
                    WHERE id = $1
                    """,
                    row["document_id"],
                )
                await audit.record_event(
                    document_id=str(row["document_id"]),
                    event_type="retried",
                    operator_id=operator_id,
                    conn=conn,
                )
    await push_job(priority, json.dumps(payload))
    _log.info("job_retried", job_id=job_id)
    return {"job_id": job_id, "status": "queued", "priority": priority}


async def requeue_document(document_id: str, priority: str, operator_id: Optional[str]) -> dict[str, Any]:
    """Re-process a completed document (complete → review path handled by the
    worker). Creates a fresh job referencing the stored archive file."""
    if priority not in JOB_PRIORITIES:
        priority = "high"
    doc = await db.fetchrow(
        "SELECT id, hash_sha256, file_path, original_name, mime_type, source_channel "
        "FROM dm_core.documents WHERE id = $1",
        document_id,
    )
    if doc is None:
        raise DMError("DM_4021")
    import uuid

    job_id = uuid.uuid4()
    payload = {
        "job_id": str(job_id),
        "document_id": document_id,
        "document_hash": doc["hash_sha256"],
        "file_path": doc["file_path"],
        "original_name": doc["original_name"],
        "mime_type": doc["mime_type"],
        "priority": priority,
        "source_channel": doc["source_channel"],
        "instruction": None,
        "retry_count": 0,
        "max_retries": 3,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "metadata": {},
        "reprocess": True,
    }
    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO dm_flux.jobs
                    (id, document_id, document_hash, priority, status, source_channel,
                     max_retries, payload_json)
                VALUES ($1,$2,$3,$4,'queued',$5,3,$6)
                """,
                job_id,
                document_id,
                doc["hash_sha256"],
                priority,
                doc["source_channel"],
                payload,
            )
            await conn.execute(
                "UPDATE dm_core.documents SET status = 'queued', queued_at = NOW() WHERE id = $1",
                document_id,
            )
    await push_job(priority, json.dumps(payload))
    return {"document_id": document_id, "job_id": str(job_id), "status": "queued"}


async def cancel_job(job_id: str, operator_id: Optional[str]) -> dict[str, Any]:
    row = await db.fetchrow("SELECT status, document_id FROM dm_flux.jobs WHERE id = $1", job_id)
    if row is None:
        raise DMError("DM_4021")
    if row["status"] not in ("queued", "failed"):
        raise DMError("DM_4027", detail=f"cannot cancel job in status {row['status']}")
    # The worker checks job status before processing and skips cancelled jobs
    # still sitting in the Redis list, so marking the DB record is sufficient.
    await db.execute(
        "UPDATE dm_flux.jobs SET status = 'cancelled', completed_at = NOW() WHERE id = $1",
        job_id,
    )
    await audit.record_action(
        action="job.cancel", resource_type="job", resource_id=job_id, operator_id=operator_id
    )
    return {"job_id": job_id, "status": "cancelled"}
