"""Deterministic Markdown renderer unit tests (no model, no DB)."""

from __future__ import annotations

from docmaster.worker.markdown_render import render_markdown


def test_title_and_meta_header():
    md = render_markdown("body text", doc_type="invoice", title="x.pdf", page_count=1)
    assert md.startswith("# x.pdf")
    assert "**Type:** invoice" in md


def test_caps_line_becomes_heading():
    md = render_markdown("INVOICE\n\n- one\n- two\n", doc_type="invoice", title="t", page_count=1)
    assert "### INVOICE" in md
    assert "- one" in md and "- two" in md


def test_page_markers_stripped_and_kv_formatted():
    src = "=== PAGE 1 OF 1 ===\nInvoice Number: INV-1\nDate: 2024-01-01\n"
    md = render_markdown(src, doc_type="invoice", title="t", page_count=1)
    assert "=== PAGE" not in md
    assert "**Invoice Number:** INV-1" in md


def test_field_table_drops_empty_values():
    md = render_markdown(
        "body", doc_type="invoice", title="t",
        field_summary=[("vendor_name", "Acme"), ("empty_field", None)],
    )
    assert "| Vendor Name | Acme |" in md
    assert "Empty Field" not in md


def test_empty_document_has_placeholder():
    md = render_markdown("", doc_type="unknown", title="scan.pdf", page_count=1)
    assert "No machine-readable text" in md


def test_long_short_line_run_reflows_as_prose():
    # >6 short lines → wrapped prose, reflowed into one paragraph (no hard breaks).
    src = "\n".join(["line %d of prose" % i for i in range(8)])
    md = render_markdown(src, doc_type="unknown", title="t", page_count=1)
    assert "  \n" not in md  # no markdown hard breaks in a reflowed paragraph
