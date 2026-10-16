"""Stage 3.5 — render OCR text into a clean Markdown body.

This is the one place a document's full text becomes a durable, human-editable
artifact. The base renderer is fully deterministic and dependency-free so it
produces identical output on the air-gapped appliance with no model present. An
optional LLM clean-up pass (gated by ``markdown_llm_cleanup``) routes through
the active provider for nicer structure, but never invents content and always
falls back to the deterministic output on any error.

Design notes:
* Both OCR text shapes are handled — the ``=== PAGE n OF m ===`` markers written
  by the engine cascade and the ``=== PAGE i ===`` markers from the embedded-text
  short-circuit (see :func:`docmaster.worker.extract._strip_page_markers`).
* Wrapped prose lines are reflowed into paragraphs; headings and list items
  break paragraphs; blank lines separate blocks. Page boundaries become
  ``## Page n`` headings only when the document has more than one page.
"""

from __future__ import annotations

import re
from typing import Optional

from ..logging_setup import get_logger

_log = get_logger("docmaster.worker.markdown")

_PAGE_MARKER = re.compile(r"=== PAGE\s+(\d+)(?:\s+OF\s+\d+)?\s*===", re.I)
_LIST_RE = re.compile(r"^\s*([-*•·]|\d+[.)])\s+(.*)$")
_NUM_LIST_RE = re.compile(r"^\s*(\d+)[.)]\s+")
_KV_RE = re.compile(r"^([A-Za-z][\w ./#&'-]{0,38}?)\s*[:：]\s+(.+)$")
_WS = re.compile(r"[ \t]+")
_SHORT_LINE = 52

_LLM_CLEANUP_PROMPT = (
    "Reformat the following extracted document text into clean, well-structured "
    "GitHub-Flavored Markdown. Preserve ALL content and facts exactly as written "
    "— do not add, remove, summarize, invent, or correct anything. Use headings, "
    "lists and tables only where the source clearly implies them. Output ONLY the "
    "Markdown, with no preamble or code fences.\n\n---\n"
)


def _is_caps_heading(line: str) -> bool:
    """A conservative heading signal: a short, colon-free, mostly-UPPERCASE line
    (e.g. ``INVOICE``, ``TERMS AND CONDITIONS``). Title-case is deliberately NOT
    treated as a heading — it over-promotes names, addresses and labels."""
    stripped = line.strip()
    if not (2 <= len(stripped) <= 60) or ":" in stripped or "：" in stripped:
        return False
    letters = [c for c in stripped if c.isalpha()]
    if len(letters) < 2:
        return False
    if any(c.islower() for c in letters):
        return False
    return len(stripped.split()) <= 8


def _kv(line: str) -> str:
    m = _KV_RE.match(line.strip())
    if m:
        label, value = m.group(1).strip(), m.group(2).strip()
        if 1 <= len(label.split()) <= 5:
            return f"**{label}:** {value}"
    return line.strip()


def _emit_list(group: list[str], out: list[str]) -> None:
    for line in group:
        m = _LIST_RE.match(line)
        rest = m.group(2).strip() if m else line.strip()
        if _NUM_LIST_RE.match(line):
            out.append(f"{_NUM_LIST_RE.match(line).group(1)}. {rest}")
        else:
            out.append(f"- {rest}")
    out.append("")


def _render_block(lines: list[str], out: list[str]) -> None:
    """Group consecutive non-empty lines (blank lines are block separators) and
    emit each group as a heading, list, preserved short-line block, or reflowed
    paragraph."""
    groups: list[list[str]] = []
    current: list[str] = []
    for raw in lines:
        if raw.strip():
            current.append(raw.rstrip())
        elif current:
            groups.append(current)
            current = []
    if current:
        groups.append(current)

    for group in groups:
        if all(_LIST_RE.match(l) for l in group):
            _emit_list(group, out)
            continue
        if len(group) == 1 and _is_caps_heading(group[0]):
            out.append(f"### {group[0].strip()}")
            out.append("")
            continue
        # Short-line block (labels / address / form fields): preserve the line
        # breaks with Markdown hard breaks instead of reflowing them away. A
        # longer run of short lines is more likely wrapped prose, so cap it.
        if 1 < len(group) <= 6 and all(len(l.strip()) <= _SHORT_LINE for l in group):
            for i, line in enumerate(group):
                suffix = "  " if i < len(group) - 1 else ""
                out.append(_kv(line) + suffix)
            out.append("")
            continue
        # Prose: reflow wrapped lines into a single paragraph.
        text = _WS.sub(" ", " ".join(l.strip() for l in group)).strip()
        if text:
            out.append(_kv(text) if _KV_RE.match(text) and len(group) == 1 else text)
            out.append("")


def _split_pages(text: str) -> list[tuple[Optional[int], str]]:
    """Return [(page_number_or_None, page_text), ...] preserving reading order."""
    if not text:
        return []
    parts = _PAGE_MARKER.split(text)
    if len(parts) == 1:
        return [(None, text)]
    pages: list[tuple[Optional[int], str]] = []
    # re.split with one capture group yields: [pre, num, body, num, body, ...]
    pre = parts[0].strip()
    if pre:
        pages.append((None, pre))
    for i in range(1, len(parts), 2):
        try:
            num = int(parts[i])
        except (ValueError, TypeError):
            num = None
        body = parts[i + 1] if i + 1 < len(parts) else ""
        pages.append((num, body))
    return pages


def _field_table(field_summary: list[tuple[str, Optional[str]]]) -> list[str]:
    rows = [(n, v) for n, v in field_summary if v not in (None, "", "null")]
    if not rows:
        return []
    out = ["## Extracted fields", "", "| Field | Value |", "| --- | --- |"]
    for name, value in rows:
        label = name.replace("_", " ").title()
        clean = _WS.sub(" ", str(value)).replace("|", "\\|").strip()
        out.append(f"| {label} | {clean} |")
    out.append("")
    return out


def render_markdown(
    text: str,
    *,
    doc_type: str = "unknown",
    title: Optional[str] = None,
    page_count: Optional[int] = None,
    field_summary: Optional[list[tuple[str, Optional[str]]]] = None,
) -> str:
    """Deterministic OCR-text → Markdown. Always safe, no dependencies."""
    pages = _split_pages(text or "")
    multi_page = len([p for p in pages if p[1].strip()]) > 1 or (page_count or 0) > 1

    header_title = (title or "Document").strip() or "Document"
    out: list[str] = [f"# {header_title}", ""]
    meta = f"> **Type:** {doc_type}"
    if page_count:
        meta += f" · **Pages:** {page_count}"
    meta += " · _Converted by DocMaster_"
    out.append(meta)
    out.append("")

    if field_summary:
        out.extend(_field_table(field_summary))

    out.append("---")
    out.append("")

    body_written = False
    for num, page_text in pages:
        block_lines = page_text.splitlines()
        if not any(l.strip() for l in block_lines):
            continue
        if multi_page and num is not None:
            out.append(f"## Page {num}")
            out.append("")
        _render_block(block_lines, out)
        body_written = True

    if not body_written:
        out.append("_No machine-readable text was extracted from this document._")
        out.append("")

    # Collapse 3+ blank lines to a single blank line.
    md = "\n".join(out)
    md = re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"
    return md


async def render(
    text: str,
    *,
    doc_type: str = "unknown",
    title: Optional[str] = None,
    page_count: Optional[int] = None,
    field_summary: Optional[list[tuple[str, Optional[str]]]] = None,
    llm_cleanup: bool = False,
) -> str:
    """Render Markdown, optionally refined by the active LLM provider.

    The deterministic render is always the fallback: any provider failure or
    unavailability returns it unchanged, so this function never raises on the
    pipeline's happy path.
    """
    base = render_markdown(
        text, doc_type=doc_type, title=title, page_count=page_count, field_summary=field_summary
    )
    if not llm_cleanup:
        return base
    plain = (text or "").strip()
    if not plain:
        return base
    try:
        from ..mind import resolve_chat_provider

        provider = await resolve_chat_provider()
        if not await provider.is_available():
            return base
        result = await provider.infer(
            prompt=_LLM_CLEANUP_PROMPT + plain[:24000],
            temperature=0.0,
        )
        cleaned = (result.get("response") or "").strip()
        # Guard against a degenerate / empty / truncated model response.
        if len(cleaned) >= max(40, len(plain) // 10):
            header = base.split("---", 1)[0].rstrip()
            return f"{header}\n\n---\n\n{cleaned}\n"
    except Exception as exc:  # pragma: no cover - defensive
        _log.warning("markdown_llm_cleanup_failed", error=str(exc))
    return base
