"""Dependency-free Markdown → .docx / .pdf generators.

The air-gapped appliance and the slim Docker runtime do not ship python-docx,
reportlab or weasyprint, so both exporters are hand-rolled from the file-format
primitives (OOXML ZIP for Word, PDF 1.4 for PDF). They intentionally support the
subset of Markdown the DocMaster renderer emits — ATX headings, bold spans,
bullet lists, pipe tables and paragraphs with hard breaks — and degrade sensibly
on anything else. No network, no external wheels, works identically everywhere.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Optional

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.*)$")
_TABLE_ROW_RE = re.compile(r"^\s*\|(.+)\|\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}.*$")


# ---------------------------------------------------------------------------
# Lightweight block model
# ---------------------------------------------------------------------------
def _parse_blocks(markdown: str) -> list[dict]:
    """Return an ordered list of {type, ...} blocks."""
    blocks: list[dict] = []
    lines = (markdown or "").replace("\r\n", "\n").split("\n")
    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        line = raw.strip()
        if not line:
            i += 1
            continue
        if line in ("---", "***", "___"):
            blocks.append({"type": "hr"})
            i += 1
            continue
        hm = _HEADING_RE.match(line)
        if hm:
            blocks.append({"type": "heading", "level": len(hm.group(1)), "text": hm.group(2).strip()})
            i += 1
            continue
        # Pipe table: a row followed by a separator row.
        if _TABLE_ROW_RE.match(line) and i + 1 < n and _TABLE_SEP_RE.match(lines[i + 1].strip()):
            rows: list[list[str]] = [_split_table_row(line)]
            i += 2  # skip header + separator
            while i < n and _TABLE_ROW_RE.match(lines[i].strip()):
                rows.append(_split_table_row(lines[i].strip()))
                i += 1
            blocks.append({"type": "table", "rows": rows})
            continue
        bm = _BULLET_RE.match(raw)
        if bm:
            items = [bm.group(1).strip()]
            i += 1
            while i < n and _BULLET_RE.match(lines[i]):
                items.append(_BULLET_RE.match(lines[i]).group(1).strip())
                i += 1
            blocks.append({"type": "list", "items": items})
            continue
        blocks.append({"type": "para", "text": line})
        i += 1
    return blocks


def _split_table_row(line: str) -> list[str]:
    inner = line.strip().strip("|")
    return [c.strip().replace("\\|", "|") for c in inner.split("|")]


def _bold_segments(text: str) -> list[tuple[str, bool]]:
    """Split text into (segment, is_bold) runs on **bold** markers."""
    out: list[tuple[str, bool]] = []
    pos = 0
    for m in _BOLD_RE.finditer(text):
        if m.start() > pos:
            out.append((text[pos : m.start()], False))
        out.append((m.group(1), True))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], False))
    return out or [(text, False)]


# ---------------------------------------------------------------------------
# DOCX (OOXML) writer
# ---------------------------------------------------------------------------
def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _docx_runs(text: str, *, bold: bool = False, size: Optional[int] = None) -> str:
    runs = []
    for seg, seg_bold in _bold_segments(text):
        if not seg:
            continue
        rpr = []
        if bold or seg_bold:
            rpr.append("<w:b/>")
        if size:
            rpr.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
        rpr_xml = f"<w:rPr>{''.join(rpr)}</w:rPr>" if rpr else ""
        runs.append(
            f'<w:r>{rpr_xml}<w:t xml:space="preserve">{_xml_escape(seg)}</w:t></w:r>'
        )
    return "".join(runs) or '<w:r><w:t xml:space="preserve"></w:t></w:r>'


def _docx_para(inner: str, *, spacing_after: int = 120) -> str:
    return f'<w:p><w:pPr><w:spacing w:after="{spacing_after}"/></w:pPr>{inner}</w:p>'


def _docx_body(blocks: list[dict]) -> str:
    parts: list[str] = []
    for b in blocks:
        if b["type"] == "heading":
            size = {1: 36, 2: 30, 3: 26}.get(b["level"], 24)
            parts.append(_docx_para(_docx_runs(b["text"], bold=True, size=size)))
        elif b["type"] == "para":
            parts.append(_docx_para(_docx_runs(b["text"])))
        elif b["type"] == "list":
            for item in b["items"]:
                parts.append(_docx_para(_docx_runs("•  " + item), spacing_after=40))
        elif b["type"] == "hr":
            parts.append(
                '<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" '
                'w:space="1" w:color="999999"/></w:pBdr></w:pPr></w:p>'
            )
        elif b["type"] == "table":
            parts.append(_docx_table(b["rows"]))
    return "".join(parts)


def _docx_table(rows: list[list[str]]) -> str:
    borders = (
        "<w:tblBorders>"
        + "".join(
            f'<w:{edge} w:val="single" w:sz="4" w:space="0" w:color="CCCCCC"/>'
            for edge in ("top", "left", "bottom", "right", "insideH", "insideV")
        )
        + "</w:tblBorders>"
    )
    tbl = [f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/>{borders}</w:tblPr>']
    for r_idx, row in enumerate(rows):
        cells = []
        for cell in row:
            header = r_idx == 0
            para = f'<w:p>{_docx_runs(cell, bold=header)}</w:p>'
            cells.append(f"<w:tc><w:tcPr><w:tcW w:w=\"0\" w:type=\"auto\"/></w:tcPr>{para}</w:tc>")
        tbl.append(f"<w:tr>{''.join(cells)}</w:tr>")
    tbl.append("</w:tbl>")
    # A trailing empty paragraph keeps Word happy after a table.
    tbl.append("<w:p/>")
    return "".join(tbl)


def markdown_to_docx(markdown: str, title: str = "Document") -> bytes:
    blocks = _parse_blocks(markdown)
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        + _docx_body(blocks)
        + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
        "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document_xml)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# PDF writer (multi-page, word-wrapped, dependency-free)
# ---------------------------------------------------------------------------
_PAGE_W, _PAGE_H = 612, 792
_MARGIN = 54
_USABLE_W = _PAGE_W - 2 * _MARGIN
_LEADING = 15


def _wrap(text: str, size: int, *, mono: bool = False) -> list[str]:
    if not text:
        return [""]
    factor = 0.60 if mono else 0.52
    max_chars = max(8, int(_USABLE_W / (size * factor)))
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        candidate = f"{cur} {w}".strip()
        if len(candidate) <= max_chars:
            cur = candidate
        else:
            if cur:
                lines.append(cur)
            # Hard-split a single over-long token.
            while len(w) > max_chars:
                lines.append(w[:max_chars])
                w = w[max_chars:]
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def _pdf_esc(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def _layout_lines(blocks: list[dict]) -> list[tuple[str, str, int, float]]:
    """Flatten blocks into (font, text, size, indent) display lines."""
    out: list[tuple[str, str, int, float]] = []
    for b in blocks:
        if b["type"] == "heading":
            size = {1: 17, 2: 14, 3: 12}.get(b["level"], 11)
            for ln in _wrap(b["text"], size):
                out.append(("F2", ln, size, 0))
            out.append(("F1", "", 6, 0))
        elif b["type"] == "para":
            text = _BOLD_RE.sub(r"\1", b["text"])
            for ln in _wrap(text, 11):
                out.append(("F1", ln, 11, 0))
            out.append(("F1", "", 5, 0))
        elif b["type"] == "list":
            for item in b["items"]:
                text = _BOLD_RE.sub(r"\1", item)
                wrapped = _wrap(text, 11)
                for idx, ln in enumerate(wrapped):
                    prefix = "•  " if idx == 0 else "   "
                    out.append(("F1", prefix + ln, 11, 14))
            out.append(("F1", "", 5, 0))
        elif b["type"] == "hr":
            out.append(("F1", "─" * 60, 9, 0))
        elif b["type"] == "table":
            for r_idx, row in enumerate(b["rows"]):
                cells = [_BOLD_RE.sub(r"\1", c) for c in row]
                text = " | ".join(cells)
                for ln in _wrap(text, 10, mono=True):
                    out.append(("F2" if r_idx == 0 else "F3", ln, 10, 0))
            out.append(("F1", "", 5, 0))
    return out


def markdown_to_pdf(markdown: str, title: str = "Document") -> bytes:
    blocks = _parse_blocks(markdown)
    display = [("F2", title, 16, 0), ("F1", "", 8, 0)] + _layout_lines(blocks)

    # Paginate.
    top_y = _PAGE_H - _MARGIN
    bottom_y = _MARGIN
    pages: list[list[tuple[str, str, int, float]]] = []
    current: list[tuple[str, str, int, float]] = []
    y = top_y
    for font, text, size, indent in display:
        step = max(_LEADING, size + 4)
        if y - step < bottom_y:
            pages.append(current)
            current = []
            y = top_y
        current.append((font, text, size, indent))
        y -= step
    if current:
        pages.append(current)
    if not pages:
        pages = [[("F1", "", 11, 0)]]

    # Build content streams.
    streams: list[bytes] = []
    for page in pages:
        ops = ["BT", f"1 0 0 1 {_MARGIN} {top_y} Tm", f"{_LEADING} TL"]
        for font, text, size, _indent in page:
            ops.append(f"/{font} {size} Tf")
            ops.append(f"({_pdf_esc(text)}) Tj")
            ops.append("T*")
        ops.append("ET")
        streams.append("\n".join(ops).encode("latin-1", "replace"))

    # Object graph: 1 Catalog, 2 Pages, 3-5 Fonts, then page/content pairs.
    fonts = [
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    n_pages = len(streams)
    first_page_obj = 6
    page_obj_nums = [first_page_obj + i * 2 for i in range(n_pages)]
    kids = " ".join(f"{num} 0 R" for num in page_obj_nums)

    objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids.encode("ascii"), n_pages),
        fonts[0],
        fonts[1],
        fonts[2],
    ]
    for i, stream in enumerate(streams):
        content_obj = first_page_obj + i * 2 + 1
        page_obj = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
            b"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> "
            b"/Contents %d 0 R >>" % (_PAGE_W, _PAGE_H, content_obj)
        )
        objs.append(page_obj)
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")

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


def markdown_to_plain(markdown: str) -> str:
    """Strip Markdown syntax for a text/plain fallback."""
    text = _BOLD_RE.sub(r"\1", markdown or "")
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*]\s+", "• ", text, flags=re.M)
    return text
