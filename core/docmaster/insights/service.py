"""Insights Engine service (v1.1): overview, trends, entities, anomalies,
natural-language query (SQL allowlist), and report generation.

Security: the NL query path NEVER generates free-form SQL. It classifies the
question against a fixed allowlist of parameterized intents. Anything that does
not match a known intent is refused — this is the pen-test-able boundary the
Phase 5 spec requires.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from .. import db
from ..errors import DMError
from ..logging_setup import get_logger

_log = get_logger("docmaster.insights")

_BUCKETS = {
    "hour": "hour",
    "day": "day",
    "week": "week",
    "month": "month",
}


async def overview() -> dict[str, Any]:
    total = await db.fetchval("SELECT COUNT(*) FROM dm_core.documents")
    by_type = await db.fetch(
        "SELECT doc_type, COUNT(*) c FROM dm_core.documents GROUP BY doc_type"
    )
    entity_count = await db.fetchval("SELECT COUNT(*) FROM dm_graph.entities")
    anomaly_count = await db.fetchval(
        "SELECT COUNT(*) FROM dm_analytics.anomalies WHERE acknowledged = FALSE"
    )
    indexed = await db.fetchval("SELECT COUNT(*) FROM dm_analytics.index_state")
    return {
        "total_documents": int(total or 0),
        "indexed_documents": int(indexed or 0),
        "entity_count": int(entity_count or 0),
        "open_anomalies": int(anomaly_count or 0),
        "by_type": {r["doc_type"]: int(r["c"]) for r in by_type},
    }


async def trends(bucket_size: str = "day", limit: int = 30) -> dict[str, Any]:
    bucket = _BUCKETS.get(bucket_size, "day")
    rows = await db.fetch(
        f"""
        SELECT DATE_TRUNC('{bucket}', processed_at) AS bucket, COUNT(*) AS c,
               ROUND(AVG(confidence_score), 1) AS avg_conf
        FROM dm_core.documents
        WHERE processed_at IS NOT NULL
        GROUP BY bucket
        ORDER BY bucket DESC
        LIMIT $1
        """,
        limit,
    )
    series = [
        {
            "bucket": r["bucket"].astimezone(timezone.utc).isoformat() if r["bucket"] else None,
            "count": int(r["c"]),
            "avg_confidence": float(r["avg_conf"]) if r["avg_conf"] is not None else None,
        }
        for r in reversed(rows)
    ]
    return {"bucket_size": bucket, "series": series}


async def entities(limit: int = 50, entity_type: Optional[str] = None) -> dict[str, Any]:
    where = "WHERE entity_type = $2" if entity_type else ""
    args: list[Any] = [limit]
    if entity_type:
        args.append(entity_type)
    rows = await db.fetch(
        f"""
        SELECT id, entity_value, entity_type, document_count, first_seen, last_seen
        FROM dm_graph.entities
        {where}
        ORDER BY document_count DESC
        LIMIT $1
        """,
        *args,
    )
    return {
        "entities": [
            {
                "id": str(r["id"]),
                "value": r["entity_value"],
                "type": r["entity_type"],
                "document_count": r["document_count"],
                "first_seen": _iso(r["first_seen"]),
                "last_seen": _iso(r["last_seen"]),
            }
            for r in rows
        ]
    }


async def entity_detail(entity_id: str) -> dict[str, Any]:
    ent = await db.fetchrow(
        "SELECT id, entity_value, entity_type, document_count FROM dm_graph.entities WHERE id = $1",
        entity_id,
    )
    if ent is None:
        raise DMError("DM_4021")
    links = await db.fetch(
        """
        SELECT er.document_id, d.original_name, d.doc_type, d.status
        FROM dm_graph.entity_documents er
        JOIN dm_core.documents d ON d.id = er.document_id
        WHERE er.entity_id = $1
        LIMIT 100
        """,
        entity_id,
    )
    return {
        "id": str(ent["id"]),
        "value": ent["entity_value"],
        "type": ent["entity_type"],
        "document_count": ent["document_count"],
        "documents": [
            {
                "document_id": str(r["document_id"]),
                "original_name": r["original_name"],
                "doc_type": r["doc_type"],
                "status": r["status"],
            }
            for r in links
        ],
    }


async def anomalies(severity: Optional[str] = None, limit: int = 50) -> dict[str, Any]:
    where = "WHERE severity = $2" if severity else ""
    args: list[Any] = [limit]
    if severity:
        args.append(severity)
    rows = await db.fetch(
        f"""
        SELECT id, anomaly_type, severity, description, document_id,
               detected_at, acknowledged
        FROM dm_analytics.anomalies
        {where}
        ORDER BY detected_at DESC
        LIMIT $1
        """,
        *args,
    )
    return {
        "anomalies": [
            {
                "id": str(r["id"]),
                "type": r["anomaly_type"],
                "severity": r["severity"],
                "description": r["description"],
                "document_id": str(r["document_id"]) if r["document_id"] else None,
                "detected_at": _iso(r["detected_at"]),
                "acknowledged": r["acknowledged"],
            }
            for r in rows
        ]
    }


async def acknowledge_anomaly(anomaly_id: str, operator_id: Optional[str]) -> dict[str, Any]:
    result = await db.execute(
        """
        UPDATE dm_analytics.anomalies
        SET acknowledged = TRUE, acknowledged_at = NOW(), acknowledged_by = $2
        WHERE id = $1
        """,
        anomaly_id,
        operator_id,
    )
    if result.endswith("0"):
        raise DMError("DM_4021")
    return {"anomaly_id": anomaly_id, "acknowledged": True}


# --- Natural-language query with a strict allowlist ------------------------
# Each intent maps a regex over the normalized question to a parameterized,
# read-only query. No user text ever reaches SQL as a fragment.
_INTENTS: list[dict[str, Any]] = [
    {
        "name": "count_by_type",
        "patterns": [r"how many .*(deed|invoice|form|handwritten|table|mixed)"],
        "sql": "SELECT doc_type, COUNT(*) c FROM dm_core.documents WHERE doc_type = $1 GROUP BY doc_type",
        "param_from": "doc_type",
    },
    {
        "name": "total_documents",
        "patterns": [r"how many documents", r"total documents", r"document count"],
        "sql": "SELECT COUNT(*) AS total FROM dm_core.documents",
    },
    {
        "name": "needs_review",
        "patterns": [r"need(s)? review", r"flagged", r"low confidence"],
        "sql": "SELECT COUNT(*) AS needs_review FROM dm_core.documents WHERE status = 'review'",
    },
    {
        "name": "failed_documents",
        "patterns": [r"failed", r"errors?"],
        "sql": "SELECT COUNT(*) AS failed FROM dm_core.documents WHERE status = 'failed'",
    },
    {
        "name": "avg_confidence",
        "patterns": [r"average confidence", r"avg confidence", r"confidence"],
        "sql": "SELECT ROUND(AVG(confidence_score),1) AS avg_confidence FROM dm_core.documents",
    },
    {
        "name": "processed_today",
        "patterns": [r"today", r"processed today"],
        "sql": (
            "SELECT COUNT(*) AS processed_today FROM dm_core.documents "
            "WHERE processed_at >= DATE_TRUNC('day', NOW() AT TIME ZONE 'UTC')"
        ),
    },
]

_DOC_TYPE_RE = re.compile(r"\b(deed|invoice|form|handwritten|table|mixed)\b")


async def nl_query(question: str) -> dict[str, Any]:
    q = question.strip().lower()
    for intent in _INTENTS:
        for pat in intent["patterns"]:
            if re.search(pat, q):
                params: list[Any] = []
                if intent.get("param_from") == "doc_type":
                    m = _DOC_TYPE_RE.search(q)
                    if not m:
                        continue
                    params.append(m.group(1))
                rows = await db.fetch(intent["sql"], *params)
                return {
                    "query": question,
                    "intent": intent["name"],
                    "results": [dict(r) for r in rows],
                    "sql_template": intent["sql"],
                }
    # No allowlisted intent matched — refuse rather than generate SQL.
    raise DMError(
        "DM_4026",
        message="Query not recognized. Try: 'how many documents', "
        "'how many invoices', 'needs review', 'average confidence', "
        "'processed today'.",
    )


async def generate_report(report_type: str, fmt: str, params: dict[str, Any], operator_id: Optional[str]) -> dict[str, Any]:
    from ..services.documents import _to_pdf  # reuse dependency-free PDF writer
    from ..config import get_config
    import os

    report_id = uuid.uuid4()
    cfg = get_config()

    # Assemble report content from read-only aggregates.
    if report_type == "volume":
        data = await trends("day", 30)
    elif report_type == "entities":
        data = await entities(50)
    elif report_type == "anomalies":
        data = await anomalies(None, 100)
    else:
        data = await overview()

    reports_dir = os.path.join(cfg.base_dir, "reports", "on-demand")
    try:
        os.makedirs(reports_dir, exist_ok=True)
    except OSError:
        reports_dir = "/tmp"
    filename = f"report_{report_type}_{report_id.hex[:8]}.{fmt}"
    path = os.path.join(reports_dir, filename)

    if fmt == "pdf":
        doc_like = {
            "original_name": f"Insights Report — {report_type}",
            "id": str(report_id),
            "doc_type": report_type,
            "status_label": "generated",
            "confidence_score": None,
            "extractions": [
                {"field_name": k, "field_value": json.dumps(v)[:120], "confidence": ""}
                for k, v in data.items()
            ],
        }
        content = _to_pdf(doc_like)
    else:
        content = json.dumps(data, indent=2, default=str).encode("utf-8")
    try:
        with open(path, "wb") as fh:
            fh.write(content)
    except OSError as exc:
        _log.warning("report_write_failed", error=str(exc))

    await db.execute(
        """
        INSERT INTO dm_reports.reports
            (id, report_type, format, file_path, params_json, generated_by)
        VALUES ($1,$2,$3,$4,$5,$6)
        """,
        report_id,
        report_type,
        fmt,
        path,
        params,
        operator_id,
    )
    return {"report_id": str(report_id), "report_type": report_type, "format": fmt, "file_path": path}


async def list_reports(limit: int = 50) -> dict[str, Any]:
    rows = await db.fetch(
        """
        SELECT id, report_type, format, file_path, generated_at
        FROM dm_reports.reports ORDER BY generated_at DESC LIMIT $1
        """,
        limit,
    )
    return {
        "reports": [
            {
                "id": str(r["id"]),
                "report_type": r["report_type"],
                "format": r["format"],
                "generated_at": _iso(r["generated_at"]),
            }
            for r in rows
        ]
    }


async def get_report_file(report_id: str) -> tuple[bytes, str, str]:
    row = await db.fetchrow(
        "SELECT report_type, format, file_path FROM dm_reports.reports WHERE id = $1",
        report_id,
    )
    if row is None:
        raise DMError("DM_4021")
    try:
        with open(row["file_path"], "rb") as fh:
            content = fh.read()
    except OSError:
        raise DMError("DM_4021", detail="report file missing")
    media = {
        "pdf": "application/pdf",
        "csv": "text/csv",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }.get(row["format"], "application/octet-stream")
    return content, media, f"report_{report_id[:8]}.{row['format']}"


def _iso(dt: Any) -> Optional[str]:
    return dt.astimezone(timezone.utc).isoformat() if dt is not None else None
