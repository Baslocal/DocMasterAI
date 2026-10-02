"""Stage 2 — Document classification (Phase 3, Stage 2).

Primary path: MobileNetV3-Small ONNX model at
``models/classifier/doc_classifier_v1.onnx`` via ONNX Runtime (<100ms CPU).
When the model or onnxruntime is absent (slim dev image), a transparent
keyword/structure heuristic over the first page's text stands in so routing and
schema selection still work. Confidence < 0.60 → ``unknown`` with the generic
schema (spec low-confidence fallback).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..logging_setup import get_logger

_log = get_logger("docmaster.worker.classify")

_MODEL_REL = "classifier/doc_classifier_v1.onnx"
_LABELS = ["deed", "invoice", "form", "handwritten", "mixed"]

_KEYWORDS = {
    "invoice": [r"\binvoice\b", r"\bbill to\b", r"\bamount due\b", r"\bsubtotal\b", r"\btax\b", r"\btotal\b"],
    "deed": [r"\bdeed\b", r"\bgrantor\b", r"\bgrantee\b", r"\bparcel\b", r"\bplot\b", r"\bland registry\b", r"\bconveyance\b"],
    "form": [r"\bform\b", r"\bapplication\b", r"\bplease print\b", r"\bsignature\b", r"\bdate of birth\b", r"\bw-?9\b"],
}


@dataclass
class Classification:
    doc_type: str = "unknown"
    confidence: float = 0.0
    is_handwritten: bool = False
    has_table: bool = False
    has_stamp: bool = False
    use_color_ocr: bool = False
    recommended_engine: str = "tesseract"
    source: str = "heuristic"
    notes: list[str] = field(default_factory=list)


def _model_path(models_dir: str) -> Path:
    return Path(models_dir) / _MODEL_REL


def classify(
    *, models_dir: str, first_page: Optional[Path], sample_text: Optional[str], filename: str
) -> Classification:
    model = _model_path(models_dir)
    if first_page and _onnx_available() and model.is_file():
        try:
            return _classify_onnx(model, first_page)
        except Exception as exc:  # fall through to heuristic
            _log.warning("onnx_classify_failed", error=str(exc))

    return _classify_heuristic(sample_text or "", filename)


def _onnx_available() -> bool:
    import importlib.util

    return importlib.util.find_spec("onnxruntime") is not None


def _classify_onnx(model: Path, first_page: Path) -> Classification:
    import numpy as np  # type: ignore
    import onnxruntime as ort  # type: ignore
    from PIL import Image  # type: ignore

    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    inp = session.get_inputs()[0]
    with Image.open(first_page) as im:
        im = im.convert("RGB").resize((224, 224))
        arr = np.asarray(im, dtype="float32") / 255.0
        arr = np.transpose(arr, (2, 0, 1))[None, ...]
    outputs = session.run(None, {inp.name: arr})
    logits = outputs[0][0]
    exp = np.exp(logits - np.max(logits))
    probs = exp / exp.sum()
    idx = int(np.argmax(probs))
    confidence = float(probs[idx])
    doc_type = _LABELS[idx] if idx < len(_LABELS) else "unknown"
    c = Classification(
        doc_type=doc_type if confidence >= 0.60 else "unknown",
        confidence=round(confidence, 4),
        is_handwritten=doc_type == "handwritten",
        source="onnx",
    )
    c.recommended_engine = _route(c)
    return c


def _classify_heuristic(text: str, filename: str) -> Classification:
    haystack = f"{filename}\n{text}".lower()
    scores: dict[str, int] = {}
    for doc_type, patterns in _KEYWORDS.items():
        scores[doc_type] = sum(1 for p in patterns if re.search(p, haystack))

    best_type = max(scores, key=scores.get) if scores else "unknown"
    best_score = scores.get(best_type, 0)

    has_table = bool(re.search(r"\b(qty|quantity|unit price|line item)\b", haystack))
    # Little or no machine-readable text on an image strongly suggests
    # handwriting or a scan that needs OCR; treat as handwritten candidate.
    text_len = len(text.strip())

    if best_score >= 2:
        confidence = min(0.95, 0.6 + 0.1 * best_score)
        doc_type = best_type
    elif best_score == 1:
        confidence = 0.55
        doc_type = best_type
    elif text_len < 40:
        doc_type = "handwritten" if "hand" in filename.lower() else "unknown"
        confidence = 0.5
    else:
        doc_type = "unknown"
        confidence = 0.5

    c = Classification(
        doc_type=doc_type if confidence >= 0.60 else "unknown",
        confidence=round(confidence, 4),
        is_handwritten=doc_type == "handwritten",
        has_table=has_table,
        source="heuristic",
    )
    if c.has_table and c.doc_type == "unknown":
        c.doc_type = "table"
    c.recommended_engine = _route(c)
    c.notes.append(f"keyword_scores={scores}")
    return c


def _route(c: Classification) -> str:
    if c.is_handwritten:
        return "kraken"
    if c.has_table:
        return "paddle"
    return "tesseract"
