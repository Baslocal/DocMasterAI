"""Synchronous PDF/image → Markdown conversion for the drag-and-drop path.

Reuses the pipeline primitives (pre-process → classify → OCR → Markdown render)
with NO queue, NO document row, NO Redis and NO embeddings — it writes nothing
durable and cleans up its throwaway workspace in a ``finally`` block. Born-digital
PDFs hit the embedded-text short-circuit and return almost instantly; scanned
input is page-capped so the single API process is never starved.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

from ..config import get_config
from ..errors import DMError
from ..logging_setup import get_logger
from ..services import config_store
from ..services.ingest import sanitize_filename
from . import classify, markdown_render, ocr, preprocess

_log = get_logger("docmaster.worker.convert")


async def convert_bytes(*, content: bytes, original_name: str, mime_type: str) -> dict[str, Any]:
    cfg = get_config()

    max_mb = await config_store.get_int("max_upload_size_mb", 50)
    if len(content) > max_mb * 1024 * 1024:
        raise DMError("DM_4024", extra={"max_mb": max_mb})

    dpi = await config_store.get_int("rasterization_dpi", 300)
    fallback_threshold = await config_store.get_float("ocr_fallback_threshold", 75) / 100.0
    olm_enabled = await config_store.get_bool("olmocr_fallback_enabled", True)
    md_cleanup = await config_store.get_bool("markdown_llm_cleanup", False)
    max_pages = await config_store.get_int("max_page_count", 50)

    filename = sanitize_filename(original_name)
    job_dir = Path(cfg.tmp_dir) / f"convert-{uuid.uuid4()}"
    job_dir.mkdir(parents=True, exist_ok=True)
    src = job_dir / f"original{Path(filename).suffix or '.bin'}"

    try:
        src.write_bytes(content)
        try:
            pre = preprocess.run(job_dir, src, mime_type, dpi=dpi)
        except preprocess.PreprocessError as exc:
            raise DMError("DM_5006", detail=f"preprocess: {exc}")

        # Cap pages for the synchronous path (digital PDFs short-circuit anyway).
        if pre.page_images and len(pre.page_images) > max_pages:
            pre.page_images = pre.page_images[:max_pages]
            pre.page_count = max_pages

        first_page = pre.page_images[0] if pre.page_images else None
        sample_text = (pre.embedded_text or "")[:4000]
        classification = classify.classify(
            models_dir=cfg.models_dir,
            first_page=first_page,
            sample_text=sample_text,
            filename=filename,
        )
        pre.use_color_ocr = classification.use_color_ocr

        ocr_result = await ocr.run(
            classification=classification,
            pre=pre,
            job_dir=job_dir,
            fallback_threshold=fallback_threshold,
            olmocr_enabled=olm_enabled,
        )
        markdown = await markdown_render.render(
            ocr_result.text,
            doc_type=classification.doc_type,
            title=original_name or "Document",
            page_count=max(1, pre.page_count),
            llm_cleanup=md_cleanup,
        )
        _log.info(
            "convert_done",
            name=filename,
            doc_type=classification.doc_type,
            engine=ocr_result.engine,
            pages=max(1, pre.page_count),
        )
        return {
            "filename": filename,
            "original_name": original_name,
            "doc_type": classification.doc_type,
            "page_count": max(1, pre.page_count),
            "engine": ocr_result.engine,
            "confidence": round(ocr_result.confidence * 100, 2),
            "char_count": len(ocr_result.text or ""),
            "markdown": markdown,
        }
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)
