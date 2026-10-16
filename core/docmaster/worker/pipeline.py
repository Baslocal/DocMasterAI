"""Pipeline orchestrator — runs the five stages for one job and writes the
results atomically (Phase 3, Stage 4 DB write transaction)."""

from __future__ import annotations

import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import db
from ..config import get_config
from ..logging_setup import get_logger
from ..services import audit, config_store
from . import classify, embed, extract, markdown_render, ocr, preprocess
from .schemas_loader import get_schema

_log = get_logger("docmaster.worker.pipeline")


class PipelineError(Exception):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


async def process_job(payload: dict[str, Any], worker_id: str) -> dict[str, Any]:
    cfg = get_config()
    job_id = payload["job_id"]
    document_id = payload["document_id"]
    doc_log = _log.bind(job_id=job_id, document_id=document_id)

    job_dir = Path(cfg.tmp_dir) / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    original = Path(payload["file_path"])

    # On reprocess the tmp copy may be gone — restore from the archive.
    if not original.is_file():
        archived = await db.fetchval(
            "SELECT file_path FROM dm_core.documents WHERE id = $1", document_id
        )
        if archived and Path(archived).is_file() and Path(archived) != original:
            original.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(archived, original)

    # --- Load tunables ----------------------------------------------------
    dpi = await config_store.get_int("rasterization_dpi", 300)
    fallback_threshold = await config_store.get_float("ocr_fallback_threshold", 75) / 100.0
    review_threshold = await config_store.get_float("review_threshold", 75)
    primary_model = await config_store.get_value("llm_primary_model", "llama3.1:8b-q4_K_M")
    use_external = await config_store.get_bool("llm_use_external_api", False)
    claude_key = await config_store.get_value("claude_api_key", "") or ""
    ctx = await config_store.get_int("llm_context_window", 8192)
    chunk_size = await config_store.get_int("chunk_size_tokens", 512)
    overlap = await config_store.get_int("chunk_overlap_tokens", 64)
    olm_enabled = await config_store.get_bool("olmocr_fallback_enabled", True)
    md_auto = await config_store.get_bool("markdown_auto_generate", True)
    md_cleanup = await config_store.get_bool("markdown_llm_cleanup", False)

    # Mark the document processing.
    await db.execute(
        """
        UPDATE dm_core.documents
        SET status = 'processing', processing_started_at = NOW()
        WHERE id = $1
        """,
        document_id,
    )
    await audit.record_event(document_id=document_id, event_type="processing_started")

    # --- Stage 1: pre-process --------------------------------------------
    try:
        pre = preprocess.run(job_dir, original, payload.get("mime_type", ""), dpi=dpi)
    except preprocess.PreprocessError as exc:
        raise PipelineError(f"preprocess: {exc}", retryable=False)

    await db.execute(
        "UPDATE dm_core.documents SET page_count = $2 WHERE id = $1",
        document_id,
        max(1, pre.page_count),
    )

    # --- Stage 2: classify ------------------------------------------------
    first_page = pre.page_images[0] if pre.page_images else None
    sample_text = (pre.embedded_text or "")[:4000]
    classification = classify.classify(
        models_dir=cfg.models_dir,
        first_page=first_page,
        sample_text=sample_text,
        filename=payload.get("original_name", ""),
    )
    pre.use_color_ocr = classification.use_color_ocr
    schema = get_schema(classification.doc_type)
    doc_log.info("classified", doc_type=classification.doc_type, confidence=classification.confidence)

    # --- Stage 3: OCR -----------------------------------------------------
    t0 = time.perf_counter()
    ocr_result = await ocr.run(
        classification=classification,
        pre=pre,
        job_dir=job_dir,
        fallback_threshold=fallback_threshold,
        olmocr_enabled=olm_enabled,
    )
    ocr_ms = int((time.perf_counter() - t0) * 1000)
    await audit.record_event(
        document_id=document_id,
        event_type="ocr_complete",
        duration_ms=ocr_ms,
        detail=f"engine={ocr_result.engine} conf={round(ocr_result.confidence,3)}",
    )

    # --- Stage 4: extract -------------------------------------------------
    t1 = time.perf_counter()
    extraction = await extract.extract(
        doc_type=classification.doc_type,
        ocr_text=ocr_result.text,
        schema=schema,
        review_threshold=review_threshold,
        primary_model=primary_model or "llama3.1:8b-q4_K_M",
        priority=payload.get("priority", "normal"),
        use_external_api=use_external,
        claude_api_key=claude_key,
        llm_context_window=ctx,
    )
    extract_ms = int((time.perf_counter() - t1) * 1000)

    final_status = "review" if extraction.needs_review else "complete"
    confidence_pct = round(extraction.mean_confidence * 100, 2)

    # --- Stage 3.5: render the Markdown body ------------------------------
    # The one point the full document text exists in-process. Deterministic by
    # default (air-gap safe); optional LLM clean-up is gated by config.
    markdown_body: str | None = None
    if md_auto:
        try:
            field_summary = [(f.field_name, f.field_value) for f in extraction.fields]
            markdown_body = await markdown_render.render(
                ocr_result.text,
                doc_type=classification.doc_type,
                title=payload.get("original_name") or "Document",
                page_count=max(1, pre.page_count),
                field_summary=field_summary,
                llm_cleanup=md_cleanup,
            )
        except Exception as exc:  # never let rendering fail the pipeline
            doc_log.warning("markdown_render_failed", error=str(exc))

    # --- Archive the original (append-only vault-style store) -------------
    archive_path = _archive_original(cfg, document_id, original)

    # --- Atomic DB write --------------------------------------------------
    async with db.get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                UPDATE dm_core.documents
                SET status = $2, doc_type = $3, confidence_score = $4,
                    processed_at = NOW(), file_path = $5, error_message = NULL
                WHERE id = $1
                """,
                document_id,
                final_status,
                classification.doc_type,
                confidence_pct,
                archive_path,
            )
            # Replace extractions (supports reprocessing).
            await conn.execute(
                "DELETE FROM dm_core.extractions WHERE document_id = $1", document_id
            )
            for f in extraction.fields:
                await conn.execute(
                    """
                    INSERT INTO dm_core.extractions
                        (document_id, field_name, field_value, field_order,
                         confidence, ocr_engine)
                    VALUES ($1,$2,$3,$4,$5,$6)
                    """,
                    document_id,
                    f.field_name,
                    f.field_value,
                    f.field_order,
                    round(min(1.0, f.confidence) * 100, 2),
                    extraction.engine,
                )
            # Persist the Markdown body. ON CONFLICT keeps reprocessing
            # idempotent but never clobbers an operator's manual edit.
            if markdown_body is not None:
                plain = extract._strip_page_markers(ocr_result.text)
                await conn.execute(
                    """
                    INSERT INTO dm_core.document_bodies
                        (document_id, markdown, plain_text, source_engine, char_count)
                    VALUES ($1,$2,$3,$4,$5)
                    ON CONFLICT (document_id) DO UPDATE SET
                        markdown = EXCLUDED.markdown,
                        plain_text = EXCLUDED.plain_text,
                        source_engine = EXCLUDED.source_engine,
                        char_count = EXCLUDED.char_count,
                        updated_at = NOW()
                    WHERE dm_core.document_bodies.is_edited = FALSE
                    """,
                    document_id,
                    markdown_body,
                    plain,
                    ocr_result.engine,
                    len(markdown_body),
                )
            await audit.record_event(
                document_id=document_id,
                event_type="extraction_complete",
                duration_ms=extract_ms,
                detail=f"engine={extraction.engine}",
                conn=conn,
            )
            if final_status == "review":
                await audit.record_event(
                    document_id=document_id,
                    event_type="flagged_for_review",
                    detail=f"confidence {confidence_pct}%",
                    conn=conn,
                )
            await conn.execute(
                """
                UPDATE dm_flux.jobs
                SET status = 'complete', completed_at = NOW(), worker_id = $2
                WHERE id = $1
                """,
                job_id,
                worker_id,
            )

    # --- Persist a content.md sibling in the archive dir (best-effort) ----
    if markdown_body is not None:
        _archive_markdown(cfg, document_id, archive_path, markdown_body)
        await audit.record_action(
            action="document.markdown_generated",
            resource_type="document",
            resource_id=document_id,
            detail={"chars": len(markdown_body), "llm_cleanup": md_cleanup},
        )

    # --- Stage 5: vector indexing (best-effort, post-commit) --------------
    try:
        await embed.embed_and_store(document_id, ocr_result.text, chunk_size, overlap)
    except Exception as exc:
        doc_log.warning("embedding_skipped", error=str(exc))

    _cleanup_tmp(job_dir)
    doc_log.info(
        "pipeline_complete",
        status=final_status,
        doc_type=classification.doc_type,
        confidence=confidence_pct,
        ocr_engine=ocr_result.engine,
        extract_engine=extraction.engine,
    )
    return {
        "document_id": document_id,
        "status": final_status,
        "doc_type": classification.doc_type,
        "confidence": confidence_pct,
    }


def _archive_original(cfg, document_id: str, original: Path) -> str:
    now = datetime.now(timezone.utc)
    dest_dir = Path(cfg.data_dir) / "documents" / f"{now.year:04d}" / f"{now.month:02d}" / document_id
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / original.name
        if original.is_file():
            shutil.copy(original, dest)
            return str(dest)
    except OSError as exc:
        _log.warning("archive_failed", error=str(exc))
    return str(original)


def _archive_markdown(cfg, document_id: str, archive_path: str, markdown: str) -> None:
    """Write content.md next to the archived original (editable artifact home)."""
    try:
        dest = Path(archive_path).parent / "content.md"
        dest.write_text(markdown, encoding="utf-8")
    except OSError as exc:
        _log.warning("markdown_archive_failed", error=str(exc))


def _cleanup_tmp(job_dir: Path) -> None:
    try:
        shutil.rmtree(job_dir, ignore_errors=True)
    except OSError:
        pass
