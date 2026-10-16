"""Document query, correction, status, stats, search and export services.

Backs the /dm/core/ routes and the Documents / Dashboard / Search UI pages.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from typing import Any, Optional

from .. import db
from ..enums import DOCUMENT_STATUSES, status_label
from ..errors import DMError
from ..logging_setup import get_logger
from . import audit, docgen

_log = get_logger("docmaster.documents")

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Allowed status transitions (Section 6 — Document Status State Machine).
_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"processing", "failed"},
    "processing": {"complete", "review", "failed"},
    "review": {"complete", "processing"},
    "failed": {"queued"},
    "complete": {"review"},
}


def _iso(dt: Any) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _doc_row(r: Any) -> dict[str, Any]:
    conf = r["confidence_score"]
    return {
        "id": str(r["id"]),
        "filename": r["filename"],
        "original_name": r["original_name"],
        "doc_type": r["doc_type"],
        "status": r["status"],
        "status_label": status_label(r["status"]),
        "confidence_score": float(conf) if conf is not None else None,
        "source_channel": r["source_channel"],
        "page_count": r["page_count"],
        "file_size_bytes": r["file_size_bytes"],
        "mime_type": r["mime_type"],
        "ingested_at": _iso(r["ingested_at"]),
        "processed_at": _iso(r["processed_at"]),
    }


async def list_documents(
    *,
    page: int = 1,
    limit: int = 25,
    status: Optional[str] = None,
    doc_type: Optional[str] = None,
    search: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict[str, Any]:
    page = max(1, page)
    limit = max(1, min(200, limit))
    offset = (page - 1) * limit

    where: list[str] = []
    args: list[Any] = []

    def add(clause: str, value: Any) -> None:
        args.append(value)
        where.append(clause.format(n=len(args)))

    if status and status != "all":
        if status not in DOCUMENT_STATUSES:
            raise DMError("DM_4026", detail=f"invalid status filter: {status}")
        add("status = ${n}", status)
    if doc_type and doc_type != "all":
        add("doc_type = ${n}", doc_type)
    if search:
        add("original_name ILIKE ${n}", f"%{search}%")
    if date_from:
        add("ingested_at >= ${n}", date_from)
    if date_to:
        add("ingested_at <= ${n}", date_to)

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    total = await db.fetchval(
        f"SELECT COUNT(*) FROM dm_core.documents{where_sql}", *args
    )

    rows = await db.fetch(
        f"""
        SELECT id, filename, original_name, hash_sha256, file_size_bytes, mime_type,
               page_count, doc_type, status, confidence_score, source_channel,
               ingested_at, processed_at
        FROM dm_core.documents
        {where_sql}
        ORDER BY ingested_at DESC
        LIMIT ${len(args) + 1} OFFSET ${len(args) + 2}
        """,
        *args,
        limit,
        offset,
    )

    counts = await status_counts()
    return {
        "items": [_doc_row(r) for r in rows],
        "page": page,
        "limit": limit,
        "total": int(total or 0),
        "pages": (int(total or 0) + limit - 1) // limit,
        "filter_counts": counts,
    }


async def status_counts() -> dict[str, int]:
    rows = await db.fetch("SELECT status, doc_count FROM dm_core.document_status_counts")
    counts = {s: 0 for s in DOCUMENT_STATUSES}
    total = 0
    for r in rows:
        counts[r["status"]] = int(r["doc_count"])
        total += int(r["doc_count"])
    counts["all"] = total
    return counts


async def get_document(document_id: str) -> dict[str, Any]:
    doc = await db.fetchrow(
        """
        SELECT d.*, o.display_name AS reviewer_name
        FROM dm_core.documents d
        LEFT JOIN dm_vault.operators o ON o.id = d.reviewed_by
        WHERE d.id = $1
        """,
        document_id,
    )
    if doc is None:
        raise DMError("DM_4021", detail=f"document {document_id} not found")

    extractions = await db.fetch(
        """
        SELECT id, field_name, field_value, field_order, confidence,
               is_corrected, original_value, corrected_at, ocr_engine
        FROM dm_core.extractions
        WHERE document_id = $1
        ORDER BY field_order, field_name
        """,
        document_id,
    )
    events = await db.fetch(
        """
        SELECT event_type, event_at, duration_ms, detail
        FROM dm_core.document_events
        WHERE document_id = $1
        ORDER BY event_at
        """,
        document_id,
    )

    result = _doc_row(doc)
    result.update(
        {
            "hash_sha256": doc["hash_sha256"],
            "file_path": doc["file_path"],
            "error_message": doc["error_message"],
            "retry_count": doc["retry_count"],
            "reviewed_at": _iso(doc["reviewed_at"]),
            "reviewer_name": doc["reviewer_name"],
            "metadata": doc["metadata_json"],
            "extractions": [
                {
                    "id": str(e["id"]),
                    "field_name": e["field_name"],
                    "field_value": e["field_value"],
                    "field_order": e["field_order"],
                    "confidence": float(e["confidence"]) if e["confidence"] is not None else None,
                    "is_corrected": e["is_corrected"],
                    "original_value": e["original_value"],
                    "corrected_at": _iso(e["corrected_at"]),
                    "ocr_engine": e["ocr_engine"],
                    "confidence_band": _band(e["confidence"]),
                }
                for e in extractions
            ],
            "timeline": [
                {
                    "event_type": ev["event_type"],
                    "event_at": _iso(ev["event_at"]),
                    "duration_ms": ev["duration_ms"],
                    "detail": ev["detail"],
                }
                for ev in events
            ],
        }
    )
    return result


def _band(confidence: Any) -> Optional[str]:
    if confidence is None:
        return None
    c = float(confidence)
    if c >= 90:
        return "high"
    if c >= 75:
        return "med"
    return "low"


async def save_corrections(
    document_id: str, corrections: list[dict[str, Any]], operator_id: str
) -> dict[str, Any]:
    doc = await db.fetchrow(
        "SELECT id FROM dm_core.documents WHERE id = $1", document_id
    )
    if doc is None:
        raise DMError("DM_4021")

    applied = 0
    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            for item in corrections:
                field_name = item["field_name"]
                new_value = item.get("field_value")
                existing = await conn.fetchrow(
                    """
                    SELECT id, field_value, is_corrected, original_value
                    FROM dm_core.extractions
                    WHERE document_id = $1 AND field_name = $2
                    """,
                    document_id,
                    field_name,
                )
                if existing is None:
                    continue
                # Preserve the first original value only.
                original = (
                    existing["original_value"]
                    if existing["is_corrected"]
                    else existing["field_value"]
                )
                await conn.execute(
                    """
                    UPDATE dm_core.extractions
                    SET field_value = $3,
                        is_corrected = TRUE,
                        original_value = $4,
                        corrected_by = $5,
                        corrected_at = NOW(),
                        confidence = 100.00
                    WHERE id = $1 AND document_id = $2
                    """,
                    existing["id"],
                    document_id,
                    new_value,
                    original,
                    operator_id,
                )
                applied += 1

            await audit.record_event(
                document_id=document_id,
                event_type="correction_saved",
                detail=f"{applied} field(s) corrected",
                operator_id=operator_id,
                conn=conn,
            )
    _log.info("corrections_saved", document_id=document_id, applied=applied)
    return {"document_id": document_id, "corrections_applied": applied}


async def update_status(
    document_id: str, new_status: str, operator_id: str
) -> dict[str, Any]:
    if new_status not in DOCUMENT_STATUSES:
        raise DMError("DM_4026", detail=f"invalid status {new_status}")
    doc = await db.fetchrow(
        "SELECT status FROM dm_core.documents WHERE id = $1", document_id
    )
    if doc is None:
        raise DMError("DM_4021")
    current = doc["status"]
    if new_status != current and new_status not in _TRANSITIONS.get(current, set()):
        raise DMError(
            "DM_4027",
            detail=f"cannot transition {current} -> {new_status}",
            extra={"from": current, "to": new_status},
        )

    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            if new_status == "complete":
                await conn.execute(
                    """
                    UPDATE dm_core.documents
                    SET status = $2, reviewed_at = NOW(), reviewed_by = $3
                    WHERE id = $1
                    """,
                    document_id,
                    new_status,
                    operator_id,
                )
                await audit.record_event(
                    document_id=document_id,
                    event_type="marked_complete",
                    operator_id=operator_id,
                    conn=conn,
                )
            else:
                await conn.execute(
                    "UPDATE dm_core.documents SET status = $2 WHERE id = $1",
                    document_id,
                    new_status,
                )
    return {"document_id": document_id, "status": new_status, "status_label": status_label(new_status)}


async def dashboard_stats() -> dict[str, Any]:
    counts = await status_counts()
    summary = await db.fetchrow(
        "SELECT processed_today, avg_confidence FROM dm_core.daily_summary"
    )
    type_rows = await db.fetch(
        """
        SELECT doc_type, COUNT(*) AS c
        FROM dm_core.documents
        GROUP BY doc_type
        ORDER BY c DESC
        """
    )
    # 7-day processing volume for the dashboard chart.
    volume_rows = await db.fetch(
        """
        SELECT DATE(processed_at) AS d, COUNT(*) AS c
        FROM dm_core.documents
        WHERE processed_at >= (NOW() AT TIME ZONE 'UTC') - INTERVAL '7 days'
        GROUP BY DATE(processed_at)
        ORDER BY d
        """
    )
    return {
        "status_counts": counts,
        "processed_today": int(summary["processed_today"] or 0) if summary else 0,
        "avg_confidence": float(summary["avg_confidence"]) if summary and summary["avg_confidence"] is not None else None,
        "total_documents": counts.get("all", 0),
        "type_breakdown": {r["doc_type"]: int(r["c"]) for r in type_rows},
        "volume_7d": [
            {"date": r["d"].isoformat() if r["d"] else None, "count": int(r["c"])}
            for r in volume_rows
        ],
    }


async def search(query: str, limit: int = 20, mode: str = "hybrid") -> dict[str, Any]:
    """Keyword (trigram) + optional semantic (pgvector) search.

    Semantic search needs an embedding of the query, which needs Ollama. When
    unavailable the service transparently falls back to keyword-only — results
    are still returned, never an error.
    """
    from ..mind import resolve_embed_provider

    embedder = await resolve_embed_provider()
    results: dict[str, dict[str, Any]] = {}
    used_mode = "keyword"

    # Keyword/trigram over filename + extracted field values.
    if mode in ("keyword", "hybrid"):
        rows = await db.fetch(
            """
            SELECT DISTINCT d.id, d.original_name, d.doc_type, d.status,
                   d.confidence_score, d.processed_at
            FROM dm_core.documents d
            LEFT JOIN dm_core.extractions e ON e.document_id = d.id
            WHERE d.original_name ILIKE $1 OR e.field_value ILIKE $1
            ORDER BY d.processed_at DESC NULLS LAST
            LIMIT $2
            """,
            f"%{query}%",
            limit,
        )
        for r in rows:
            results[str(r["id"])] = {
                "id": str(r["id"]),
                "original_name": r["original_name"],
                "doc_type": r["doc_type"],
                "status": r["status"],
                "confidence_score": float(r["confidence_score"]) if r["confidence_score"] is not None else None,
                "match_type": "keyword",
                "snippet": None,
            }

    if mode in ("semantic", "hybrid") and await embedder.is_available():
        try:
            vec = await embedder.embed(query)
            vec_literal = "[" + ",".join(str(x) for x in vec) + "]"
            rows = await db.fetch(
                """
                SELECT em.document_id, em.chunk_text, d.original_name, d.doc_type,
                       d.status, d.confidence_score,
                       1 - (em.embedding <=> $1::vector) AS score
                FROM dm_core.embeddings em
                JOIN dm_core.documents d ON d.id = em.document_id
                ORDER BY em.embedding <=> $1::vector
                LIMIT $2
                """,
                vec_literal,
                limit,
            )
            used_mode = "semantic" if mode == "semantic" else "hybrid"
            for r in rows:
                did = str(r["document_id"])
                results[did] = {
                    "id": did,
                    "original_name": r["original_name"],
                    "doc_type": r["doc_type"],
                    "status": r["status"],
                    "confidence_score": float(r["confidence_score"]) if r["confidence_score"] is not None else None,
                    "match_type": "semantic",
                    "score": round(float(r["score"]), 4),
                    "snippet": (r["chunk_text"] or "")[:240],
                }
        except DMError as exc:
            _log.warning("semantic_search_degraded", error=exc.code)

    return {"query": query, "mode": used_mode, "count": len(results), "results": list(results.values())}


async def _body_row(document_id: str) -> Optional[dict[str, Any]]:
    return await db.fetchrow(
        """
        SELECT markdown, edited_markdown, plain_text, source_engine, char_count,
               is_edited, updated_at
        FROM dm_core.document_bodies WHERE document_id = $1
        """,
        document_id,
    )


def _effective_markdown(row: Optional[dict[str, Any]]) -> Optional[str]:
    if row is None:
        return None
    if row["is_edited"] and row["edited_markdown"]:
        return row["edited_markdown"]
    return row["markdown"]


def _summary_markdown(doc: dict[str, Any]) -> str:
    """Fallback body built from the structured fields (pre-0003 documents)."""
    lines = [f"# {doc['original_name']}", "", f"> **Type:** {doc['doc_type']} · _DocMaster_", ""]
    if doc.get("extractions"):
        lines += ["## Extracted fields", "", "| Field | Value |", "| --- | --- |"]
        for e in doc["extractions"]:
            label = (e["field_name"] or "").replace("_", " ").title()
            value = (e["field_value"] or "").replace("|", "\\|")
            lines.append(f"| {label} | {value} |")
    return "\n".join(lines) + "\n"


async def get_markdown(document_id: str) -> dict[str, Any]:
    """Return the Markdown body for the detail view / editor."""
    doc = await db.fetchrow(
        "SELECT id, original_name, doc_type, status FROM dm_core.documents WHERE id = $1",
        document_id,
    )
    if doc is None:
        raise DMError("DM_4021", detail=f"document {document_id} not found")
    row = await _body_row(document_id)
    markdown = _effective_markdown(row)
    reconstructed = False
    if markdown is None:
        # Reconstruct from a full-text 'content' extraction if present.
        content = await db.fetchval(
            "SELECT field_value FROM dm_core.extractions "
            "WHERE document_id = $1 AND field_name = 'content' LIMIT 1",
            document_id,
        )
        markdown = content or ""
        reconstructed = bool(content)
    return {
        "document_id": document_id,
        "original_name": doc["original_name"],
        "doc_type": doc["doc_type"],
        "markdown": markdown,
        "is_edited": bool(row["is_edited"]) if row else False,
        "source_engine": row["source_engine"] if row else None,
        "char_count": len(markdown or ""),
        "available": row is not None or reconstructed,
        "reconstructed": reconstructed,
        "updated_at": _iso(row["updated_at"]) if row else None,
    }


async def save_body(document_id: str, markdown: str, operator_id: str) -> dict[str, Any]:
    """Persist an operator-edited Markdown body (human-authoritative)."""
    doc = await db.fetchrow("SELECT id FROM dm_core.documents WHERE id = $1", document_id)
    if doc is None:
        raise DMError("DM_4021")
    markdown = markdown or ""
    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO dm_core.document_bodies
                    (document_id, edited_markdown, is_edited, edited_by, char_count)
                VALUES ($1, $2, TRUE, $3, $4)
                ON CONFLICT (document_id) DO UPDATE SET
                    edited_markdown = EXCLUDED.edited_markdown,
                    is_edited = TRUE,
                    edited_by = EXCLUDED.edited_by,
                    char_count = EXCLUDED.char_count,
                    updated_at = NOW()
                """,
                document_id,
                markdown,
                operator_id,
                len(markdown),
            )
    await audit.record_action(
        action="document.body_edited",
        resource_type="document",
        resource_id=document_id,
        operator_id=operator_id,
        detail={"chars": len(markdown)},
    )
    _log.info("body_saved", document_id=document_id, chars=len(markdown))
    return {"document_id": document_id, "saved": True, "char_count": len(markdown)}


async def export_body(markdown: str, fmt: str, filename: str = "document") -> tuple[bytes, str, str]:
    """Export arbitrary Markdown (e.g. drag-and-drop convert output) without a
    stored document. Used by the convert modal and the editor."""
    from .ingest import sanitize_filename

    stem = sanitize_filename(filename).rsplit(".", 1)[0] or "document"
    md = markdown or ""
    if fmt == "md":
        return md.encode("utf-8"), "text/markdown", f"{stem}.md"
    if fmt == "txt":
        return docgen.markdown_to_plain(md).encode("utf-8"), "text/plain", f"{stem}.txt"
    if fmt == "docx":
        return docgen.markdown_to_docx(md, stem), _DOCX_MIME, f"{stem}.docx"
    if fmt == "pdf":
        return docgen.markdown_to_pdf(md, stem), "application/pdf", f"{stem}.pdf"
    raise DMError("DM_4026", detail=f"unsupported export format {fmt}")


async def export_document(document_id: str, fmt: str, operator_id: str) -> tuple[bytes, str, str]:
    """Return (content_bytes, media_type, filename)."""
    doc = await get_document(document_id)
    base = f"docmaster_{document_id[:8]}"

    await audit.record_event(
        document_id=document_id, event_type="exported", detail=f"format={fmt}", operator_id=operator_id
    )

    if fmt == "json":
        payload = json.dumps(doc, indent=2).encode("utf-8")
        return payload, "application/json", f"{base}.json"

    # Markdown / Word / PDF are body-aware: export the edited or generated body
    # when present, falling back to a field summary for pre-0003 documents.
    if fmt in ("md", "docx", "pdf"):
        body = _effective_markdown(await _body_row(document_id))
        if fmt == "pdf" and not body:
            return _to_pdf(doc), "application/pdf", f"{base}.pdf"
        md = body or _summary_markdown(doc)
        if fmt == "md":
            return md.encode("utf-8"), "text/markdown", f"{base}.md"
        if fmt == "docx":
            return docgen.markdown_to_docx(md, doc["original_name"]), _DOCX_MIME, f"{base}.docx"
        return docgen.markdown_to_pdf(md, doc["original_name"]), "application/pdf", f"{base}.pdf"

    if fmt in ("csv", "xlsx"):
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["field_name", "field_value", "confidence", "is_corrected", "ocr_engine"])
        for e in doc["extractions"]:
            writer.writerow(
                [e["field_name"], e["field_value"], e["confidence"], e["is_corrected"], e["ocr_engine"]]
            )
        content = buf.getvalue().encode("utf-8")
        if fmt == "csv":
            return content, "text/csv", f"{base}.csv"
        # xlsx best-effort: emit CSV bytes with xlsx-friendly name when the
        # openpyxl dependency is not vendored in this build.
        try:
            return _to_xlsx(doc), (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            ), f"{base}.xlsx"
        except Exception:
            return content, "text/csv", f"{base}.csv"

    if fmt == "pdf":
        return _to_pdf(doc), "application/pdf", f"{base}.pdf"

    raise DMError("DM_4026", detail=f"unsupported export format {fmt}")


def _to_xlsx(doc: dict[str, Any]) -> bytes:
    from openpyxl import Workbook  # optional dependency

    wb = Workbook()
    ws = wb.active
    ws.title = "Extraction"
    ws.append(["field_name", "field_value", "confidence", "is_corrected", "ocr_engine"])
    for e in doc["extractions"]:
        ws.append([e["field_name"], e["field_value"], e["confidence"], e["is_corrected"], e["ocr_engine"]])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _to_pdf(doc: dict[str, Any]) -> bytes:
    """Minimal single-page PDF summary with no external dependency.

    Produces a valid PDF 1.4 document. For richly formatted reports the
    Insights report generator (v1.1) uses a full PDF toolkit; this is the
    dependency-free document export path.
    """
    lines = [
        f"DocMaster Export — {doc['original_name']}",
        f"Document ID: {doc['id']}",
        f"Type: {doc['doc_type']}   Status: {doc['status_label']}",
        f"Confidence: {doc.get('confidence_score')}",
        "",
        "Extracted fields:",
    ]
    for e in doc["extractions"]:
        lines.append(f"  - {e['field_name']}: {e['field_value']}  ({e['confidence']}%)")

    def esc(s: str) -> str:
        return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    text_ops = ["BT", "/F1 11 Tf", "14 TL", "60 760 Td"]
    for ln in lines:
        text_ops.append(f"({esc(ln)}) Tj")
        text_ops.append("T*")
    text_ops.append("ET")
    stream = "\n".join(text_ops).encode("latin-1", "replace")

    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf = io.BytesIO()
    pdf.write(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, start=1):
        offsets.append(pdf.tell())
        pdf.write(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    xref_pos = pdf.tell()
    pdf.write(b"xref\n0 %d\n" % (len(objs) + 1))
    pdf.write(b"0000000000 65535 f \n")
    for off in offsets:
        pdf.write(b"%010d 00000 n \n" % off)
    pdf.write(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF"
        % (len(objs) + 1, xref_pos)
    )
    return pdf.getvalue()
