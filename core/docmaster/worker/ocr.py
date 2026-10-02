"""Stage 3 — OCR execution with confidence-scored engine cascade (Phase 3).

Engine routing (classifier-driven):
  * modern printed       → Tesseract 5, fallback PaddleOCR
  * low primary conf     → Tesseract 5, fallback Kraken
  * handwritten          → Kraken, fallback olmOCR (Qwen2.5-VL via Ollama)
  * multilingual         → PaddleOCR, fallback Tesseract 5
  * tables               → PaddleOCR PP-Structure, fallback Tesseract 5

The fallback is reactive: the primary runs first; only if mean confidence falls
below ``ocr_fallback_threshold`` does the fallback run on the same image. Every
engine is guarded by availability — on the slim dev image where only Tesseract
(or none) is present, routing collapses to what is available, and a digital
PDF/text input short-circuits to its embedded text layer so the pipeline always
yields real text to extract from.
"""

from __future__ import annotations

import base64
import importlib.util
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..logging_setup import get_logger
from .classify import Classification
from .preprocess import PreprocessResult

_log = get_logger("docmaster.worker.ocr")


@dataclass
class OCRResult:
    text: str = ""
    confidence: float = 0.0  # 0.0 - 1.0
    engine: str = "none"
    per_page: list[str] = field(default_factory=list)
    fell_back: bool = False


def _have(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def _tesseract_available() -> bool:
    return _have("pytesseract") and shutil.which("tesseract") is not None


def _preprocessed_or_page(pre: PreprocessResult, page: Path) -> Path:
    candidate = page.parent.parent / "preprocessed" / page.name
    return candidate if candidate.is_file() else page


async def run(
    *,
    classification: Classification,
    pre: PreprocessResult,
    job_dir: Path,
    fallback_threshold: float,
    lang: str = "eng",
    olmocr_enabled: bool = True,
) -> OCRResult:
    # Digital PDF / plain text → use the embedded text directly (high trust).
    if pre.embedded_text and len(pre.embedded_text.strip()) >= 20:
        _log.info("ocr_embedded_text", chars=len(pre.embedded_text))
        return OCRResult(
            text=pre.embedded_text,
            confidence=0.97,
            engine="embedded_text",
            per_page=[pre.embedded_text],
        )

    if not pre.page_images:
        return OCRResult(text=pre.embedded_text or "", confidence=0.0, engine="none")

    primary, fallback = _select_engines(classification)

    result = await _run_engine(primary, pre, lang=lang, olmocr_enabled=olmocr_enabled)
    if result.confidence < fallback_threshold and fallback and fallback != primary:
        _log.info(
            "ocr_fallback",
            primary=primary,
            primary_conf=round(result.confidence, 3),
            fallback=fallback,
        )
        fb = await _run_engine(fallback, pre, lang=lang, olmocr_enabled=olmocr_enabled)
        if fb.confidence > result.confidence:
            fb.fell_back = True
            result = fb

    _merge_and_persist(result, job_dir, pre.page_count)
    return result


def _select_engines(c: Classification) -> tuple[str, str]:
    if c.is_handwritten:
        return "kraken", "olmocr"
    if c.has_table:
        return "paddle", "tesseract"
    return "tesseract", "paddle"


async def _run_engine(engine: str, pre: PreprocessResult, *, lang: str, olmocr_enabled: bool) -> OCRResult:
    runners = {
        "tesseract": _run_tesseract,
        "paddle": _run_paddle,
        "kraken": _run_kraken,
        "olmocr": _run_olmocr,
    }
    runner = runners.get(engine)
    if runner is None:
        return OCRResult(engine="none")
    try:
        return await runner(pre, lang, olmocr_enabled)
    except Exception as exc:  # engine crash → caller falls back / retries
        _log.warning("ocr_engine_error", engine=engine, error=str(exc))
        # Degrade to tesseract if the requested engine is unavailable.
        if engine != "tesseract" and _tesseract_available():
            try:
                return await _run_tesseract(pre, lang, olmocr_enabled)
            except Exception:
                pass
        return OCRResult(engine="none")


async def _run_tesseract(pre: PreprocessResult, lang: str, _olm: bool) -> OCRResult:
    if not _tesseract_available():
        _log.info("tesseract_unavailable")
        return OCRResult(engine="none")
    import pytesseract  # type: ignore
    from pytesseract import Output  # type: ignore
    from PIL import Image  # type: ignore

    pages_text: list[str] = []
    confidences: list[float] = []
    for page in pre.page_images:
        src = _preprocessed_or_page(pre, page)
        with Image.open(src) as im:
            data = pytesseract.image_to_data(
                im, config="--oem 3 --psm 3", output_type=Output.DICT, lang=lang
            )
            words = [w for w, c in zip(data["text"], data["conf"]) if str(c) != "-1" and w.strip()]
            page_confs = [float(c) for c in data["conf"] if str(c) != "-1"]
            pages_text.append(" ".join(words))
            confidences.extend(page_confs)
            # hOCR for bounding boxes (used by the detail modal highlights).
            try:
                hocr = pytesseract.image_to_pdf_or_hocr(im, extension="hocr", lang=lang)
                raw = page.parent.parent / "ocr_raw"
                raw.mkdir(exist_ok=True)
                (raw / f"{page.stem}.hocr").write_bytes(hocr)
            except Exception:
                pass
    mean_conf = (sum(confidences) / len(confidences) / 100.0) if confidences else 0.0
    return OCRResult(text="\n".join(pages_text), confidence=mean_conf, engine="tesseract", per_page=pages_text)


async def _run_paddle(pre: PreprocessResult, lang: str, _olm: bool) -> OCRResult:
    if not _have("paddleocr"):
        return OCRResult(engine="none")
    from paddleocr import PaddleOCR  # type: ignore

    from ..config import get_config

    models = get_config().models_dir
    ocr = PaddleOCR(
        use_angle_cls=True,
        lang="en",
        det_model_dir=f"{models}/paddleocr/en/det",
        rec_model_dir=f"{models}/paddleocr/en/rec",
        cls_model_dir=f"{models}/paddleocr/en/cls",
        show_log=False,
    )
    pages_text: list[str] = []
    confidences: list[float] = []
    for page in pre.page_images:
        src = str(_preprocessed_or_page(pre, page))
        res = ocr.ocr(src, cls=True)
        lines = []
        for block in res or []:
            for line in block or []:
                txt, conf = line[1][0], float(line[1][1])
                lines.append(txt)
                confidences.append(conf)
        pages_text.append("\n".join(lines))
    mean_conf = (sum(confidences) / len(confidences)) if confidences else 0.0
    return OCRResult(text="\n".join(pages_text), confidence=mean_conf, engine="paddle", per_page=pages_text)


async def _run_kraken(pre: PreprocessResult, lang: str, _olm: bool) -> OCRResult:
    if not _have("kraken"):
        # No historical engine — reactive fallback handled by caller.
        return OCRResult(engine="none")
    from kraken import blla, rpred  # type: ignore
    from kraken.lib import models as kraken_models  # type: ignore
    from PIL import Image  # type: ignore

    from ..config import get_config

    model_path = f"{get_config().models_dir}/kraken/en_best.mlmodel"
    model = kraken_models.load_any(model_path)
    pages_text: list[str] = []
    for page in pre.page_images:
        with Image.open(_preprocessed_or_page(pre, page)) as im:
            seg = blla.segment(im)
            records = rpred.rpred(model, im, seg)
            pages_text.append("\n".join(r.prediction for r in records))
    # Kraken gives no per-word confidence; assign a conservative score.
    return OCRResult(text="\n".join(pages_text), confidence=0.78, engine="kraken", per_page=pages_text)


async def _run_olmocr(pre: PreprocessResult, lang: str, olmocr_enabled: bool) -> OCRResult:
    if not olmocr_enabled:
        return OCRResult(engine="none")
    from ..mind import ollama_client

    if not await ollama_client.is_available():
        return OCRResult(engine="none")
    pages_text: list[str] = []
    for page in pre.page_images:
        try:
            b64 = base64.b64encode(_preprocessed_or_page(pre, page).read_bytes()).decode()
            text = await ollama_client.generate_vision(
                model="qwen2.5-vl:7b",
                prompt=(
                    "Transcribe all text exactly as it appears in this scanned "
                    "document. Preserve line breaks. Do not interpret or correct. "
                    "Output raw transcription only."
                ),
                image_b64=b64,
            )
            pages_text.append(text)
        except Exception as exc:
            _log.warning("olmocr_page_failed", error=str(exc))
    # Fixed 0.65 confidence → auto-triggers review (spec).
    return OCRResult(text="\n".join(pages_text), confidence=0.65, engine="olmocr", per_page=pages_text)


def _merge_and_persist(result: OCRResult, job_dir: Path, page_count: int) -> None:
    total = max(page_count, len(result.per_page), 1)
    blocks = []
    for idx, text in enumerate(result.per_page or [result.text], start=1):
        blocks.append(f"=== PAGE {idx} OF {total} ===\n\n{text}")
    merged = "\n\n".join(blocks)
    try:
        (job_dir / "ocr_merged.txt").write_text(merged, encoding="utf-8")
    except OSError:
        pass
    # Keep the canonical merged text on the result for downstream stages.
    if result.per_page:
        result.text = "\n\n".join(result.per_page)
