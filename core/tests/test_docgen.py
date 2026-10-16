"""Dependency-free docx / pdf generator unit tests."""

from __future__ import annotations

import io
import zipfile

from docmaster.services import docgen

_MD = (
    "# Title\n\n## Section\n\n"
    "| Field | Value |\n| --- | --- |\n| Vendor | Acme |\n| Total | 500.00 |\n\n"
    "- first point\n- second **bold** point\n\n"
    "A paragraph with **bold** and `code` and enough words to exercise the word "
    "wrapping logic so it spans more than a single line of the rendered page.\n"
)


def test_markdown_to_docx_is_valid_openxml():
    data = docgen.markdown_to_docx(_MD, "Doc")
    assert data[:2] == b"PK"
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.testzip() is None
    names = z.namelist()
    assert "word/document.xml" in names and "[Content_Types].xml" in names
    body = z.read("word/document.xml").decode("utf-8")
    assert "<w:tbl>" in body          # table rendered
    assert "Section" in body          # heading content present
    assert "<w:b/>" in body           # bold run emitted


def test_markdown_to_pdf_structure():
    data = docgen.markdown_to_pdf(_MD, "Doc")
    assert data.startswith(b"%PDF-1.4")
    assert b"/Type /Catalog" in data
    assert b"/Type /Pages" in data
    assert data.rstrip().endswith(b"%%EOF")


def test_markdown_to_plain_strips_syntax():
    out = docgen.markdown_to_plain("# H\n\n- item\n\n**bold** text\n")
    assert "#" not in out
    assert "**" not in out
    assert "• item" in out
