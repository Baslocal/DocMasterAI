"""Stage 4 — LLM extraction (Phase 3, Stage 4).

Builds a schema-driven prompt, calls the local Ollama model in JSON mode at
temperature 0.0 (mandatory — deterministic + valid JSON), validates the output
against the schema, and decides ``complete`` vs ``review``.

Hybrid routing: when ``llm_use_external_api`` is on, a Claude API key is
configured, and the job is high priority with connectivity, extraction routes
to Claude; otherwise local Ollama. ``ocr_engine`` on each extraction row
records which model performed the extraction (audit trail).

Offline fallback: when no LLM runtime is reachable (air-gapped bring-up, this
dev container), a deterministic schema-aware extractor derives field values
with regex/structure heuristics so the pipeline still produces structured,
confidence-scored output. Such rows are tagged ``offline-extractor`` and their
confidences are deliberately conservative so required fields fall to review.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from ..logging_setup import get_logger
from ..mind import ollama_client

_log = get_logger("docmaster.worker.extract")

SYSTEM_PROMPT = (
    "You are a precise document data extraction assistant. You extract specific "
    "information from OCR-processed documents.\n\n"
    "Rules:\n"
    "1. Extract ONLY information explicitly present in the document text\n"
    "2. Do NOT invent, infer, or assume values not in the text\n"
    "3. If a field is not found, set its value to null\n"
    "4. Return ONLY valid JSON — no preamble, no explanation, no markdown fences\n"
    "5. Dates must be in YYYY-MM-DD format\n"
    "6. Preserve exact spelling found in the document for names and addresses\n"
)


@dataclass
class ExtractedField:
    field_name: str
    field_value: Optional[str]
    confidence: float  # 0.0 - 1.0
    field_order: int
    source_page: int = 1


@dataclass
class ExtractionResult:
    fields: list[ExtractedField] = field(default_factory=list)
    engine: str = "offline-extractor"
    mean_confidence: float = 0.0
    needs_review: bool = False
    raw_output: Optional[str] = None


def build_user_prompt(doc_type: str, ocr_text: str, schema: dict) -> str:
    field_lines = []
    for f in schema.get("fields", []):
        req = "required" if f.get("required") else "optional"
        extra = f" (example: {f['example']})" if f.get("example") else ""
        field_lines.append(f"- {f['name']} ({f['type']}, {req}): {f['description']}{extra}")
    return (
        f"Extract the following fields from this {doc_type} document:\n\n"
        + "\n".join(field_lines)
        + "\n\nDocument text (OCR output):\n---\n"
        + ocr_text[:24000]
        + "\n---\n\n"
        'Return a JSON object with this exact structure:\n'
        '{"fields": [{"name": "field_name_from_schema", "value": "extracted value or null", '
        '"confidence": 0.0, "source_page": 1}]}\n\n'
        "Confidence scoring guide:\n"
        "- 0.90-1.00: Value found clearly and unambiguously\n"
        "- 0.75-0.89: Value found but required minor interpretation\n"
        "- 0.60-0.74: Value inferred from context\n"
        "- Below 0.60: Very uncertain — flag for human review\n"
    )


async def extract(
    *,
    doc_type: str,
    ocr_text: str,
    schema: dict,
    review_threshold: float,
    primary_model: str,
    priority: str = "normal",
    use_external_api: bool = False,
    claude_api_key: str = "",
    llm_context_window: int = 8192,
) -> ExtractionResult:
    order_map = {f["name"]: i for i, f in enumerate(schema.get("fields", []))}

    # --- Hybrid routing decision -----------------------------------------
    engine_used = primary_model
    raw: Optional[str] = None
    parsed: Optional[dict] = None

    if use_external_api and claude_api_key and priority == "high":
        parsed, raw, ok = await _try_claude(doc_type, ocr_text, schema, claude_api_key)
        if ok:
            engine_used = "claude_api"

    if parsed is None and await ollama_client.is_available():
        try:
            raw = await ollama_client.chat_json(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=build_user_prompt(doc_type, ocr_text, schema),
                model=primary_model,
                num_ctx=llm_context_window,
                temperature=0.0,
            )
            parsed = _safe_json(raw)
            engine_used = primary_model
        except Exception as exc:
            _log.warning("llm_extract_failed", error=str(exc))

    if parsed is not None:
        result = _from_llm(parsed, schema, order_map, engine_used, raw)
    else:
        # Offline deterministic path.
        result = _offline_extract(doc_type, ocr_text, schema, order_map)

    _finalize(result, schema, review_threshold)
    _log.info(
        "extract_done",
        engine=result.engine,
        fields=len(result.fields),
        mean_conf=round(result.mean_confidence, 3),
        needs_review=result.needs_review,
    )
    return result


def _safe_json(raw: str) -> Optional[dict]:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Strip markdown fences / preamble as a last resort (JSON-mode edge).
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                return None
    return None


def _from_llm(parsed: dict, schema: dict, order_map: dict, engine: str, raw: Optional[str]) -> ExtractionResult:
    result = ExtractionResult(engine=engine, raw_output=raw)
    by_name = {f.get("name"): f for f in parsed.get("fields", []) if isinstance(f, dict)}
    for spec in schema.get("fields", []):
        name = spec["name"]
        item = by_name.get(name, {})
        value = item.get("value")
        if value in ("", "null", None):
            value = None
        conf = _coerce_conf(item.get("confidence"))
        if value is None:
            conf = min(conf, 0.3)
        value = _normalize_value(spec, value)
        result.fields.append(
            ExtractedField(
                field_name=name,
                field_value=None if value is None else str(value),
                confidence=conf,
                field_order=order_map.get(name, 0),
                source_page=int(item.get("source_page", 1) or 1),
            )
        )
    return result


def _coerce_conf(value: Any) -> float:
    try:
        c = float(value)
    except (TypeError, ValueError):
        return 0.5
    if c > 1.0:  # model returned a percentage
        c = c / 100.0
    return max(0.0, min(1.0, c))


def _normalize_value(spec: dict, value: Any) -> Any:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if spec.get("type") == "date":
        iso = _normalize_date(text)
        return iso or text
    return text


_DATE_PATTERNS = [
    ("%Y-%m-%d", re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")),
    ("%m/%d/%Y", re.compile(r"\b(\d{1,2}/\d{1,2}/\d{4})\b")),
    ("%d/%m/%Y", re.compile(r"\b(\d{1,2}/\d{1,2}/\d{4})\b")),
    ("%B %d, %Y", re.compile(r"\b([A-Za-z]+ \d{1,2},? \d{4})\b")),
    ("%d %B %Y", re.compile(r"\b(\d{1,2} [A-Za-z]+ \d{4})\b")),
]


def _normalize_date(text: str) -> Optional[str]:
    for fmt, pattern in _DATE_PATTERNS:
        m = pattern.search(text)
        if m:
            raw = m.group(1).replace(",", "")
            for try_fmt in (fmt, fmt.replace(",", "")):
                try:
                    return datetime.strptime(raw, try_fmt.replace(",", "")).strftime("%Y-%m-%d")
                except ValueError:
                    continue
    return None


# --- Offline deterministic extractor ---------------------------------------
_AMOUNT_RE = re.compile(r"(?:total|amount due|grand total|balance)[^\d]{0,20}([$£€]?\s?[\d,]+\.?\d{0,2})", re.I)
_INVOICE_RE = re.compile(r"invoice\s*(?:no\.?|number|num|#)\s*[:#]?\s*([A-Za-z0-9][\w\-/]{2,})", re.I)
_PLOT_RE = re.compile(r"(?:lot|plot|parcel)\s*(?:no\.?|number|#)?\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/]{2,})", re.I)


def _offline_extract(doc_type: str, text: str, schema: dict, order_map: dict) -> ExtractionResult:
    result = ExtractionResult(engine="offline-extractor")
    clean = _strip_page_markers(text)

    if schema.get("full_text_only"):
        content = clean.strip()
        result.fields.append(
            ExtractedField(
                field_name="content",
                field_value=content or None,
                confidence=0.9 if content else 0.2,
                field_order=0,
            )
        )
        return result

    for spec in schema.get("fields", []):
        name = spec["name"]
        ftype = spec.get("type")
        value: Optional[str] = None
        conf = 0.0

        if ftype == "date":
            iso = _normalize_date(clean)
            if iso:
                value, conf = iso, 0.72
        elif ftype == "number" or name in {"total_amount"}:
            m = _AMOUNT_RE.search(clean)
            if m:
                value = re.sub(r"[^\d.]", "", m.group(1)) or None
                conf = 0.7 if value else 0.0
        elif name in {"invoice_number"}:
            m = _INVOICE_RE.search(clean)
            if m:
                value, conf = m.group(1).strip(), 0.72
        elif name in {"plot_number", "identifier"}:
            m = _PLOT_RE.search(clean)
            if m:
                value, conf = m.group(1).strip(), 0.68
        else:
            value, conf = _label_lookup(name, clean)

        result.fields.append(
            ExtractedField(
                field_name=name,
                field_value=value,
                confidence=conf,
                field_order=order_map.get(name, 0),
            )
        )
    return result


def _label_lookup(field_name: str, text: str) -> tuple[Optional[str], float]:
    """Find a value near a label that resembles the field name."""
    label = field_name.replace("_", " ")
    synonyms = {
        "owner name": ["owner", "grantee", "owner name"],
        "vendor name": ["vendor", "from", "seller", "supplier"],
        "grantor name": ["grantor", "seller"],
        "property address": ["property address", "address", "premises"],
        "full name": ["name", "full name", "applicant"],
        "bill to": ["bill to", "customer", "sold to"],
    }
    keys = synonyms.get(label, [label])
    for key in keys:
        # Allow a few extra label words before the colon, e.g. "Vendor Name:".
        pattern = re.compile(rf"{re.escape(key)}\b[^:\n]{{0,24}}[:\-]\s*(.+)", re.I)
        for line in text.splitlines():
            m = pattern.search(line.strip())
            if m:
                value = m.group(1).strip()
                if value:
                    return value[:200], 0.66
    return None, 0.0


def _strip_page_markers(text: str) -> str:
    return re.sub(r"=== PAGE \d+( OF \d+)? ===", "", text or "").strip()


def _finalize(result: ExtractionResult, schema: dict, review_threshold: float) -> None:
    confidences = [f.confidence for f in result.fields]
    result.mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0

    threshold = review_threshold / 100.0 if review_threshold > 1 else review_threshold
    required = {f["name"] for f in schema.get("fields", []) if f.get("required")}
    # Review if ANY required field is below the threshold (spec: not just mean).
    for f in result.fields:
        if f.field_name in required and (f.field_value is None or f.confidence < threshold):
            result.needs_review = True
            break


async def _try_claude(doc_type: str, ocr_text: str, schema: dict, api_key: str):
    """Optional hybrid path to the Claude API for high-priority jobs with
    connectivity. Returns (parsed, raw, ok)."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": "claude-sonnet-5-5",
                    "max_tokens": 2048,
                    "system": SYSTEM_PROMPT,
                    "messages": [
                        {"role": "user", "content": build_user_prompt(doc_type, ocr_text, schema)}
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["content"][0]["text"]
            return _safe_json(content), content, True
    except Exception as exc:
        _log.warning("claude_extract_failed", error=str(exc))
        return None, None, False
