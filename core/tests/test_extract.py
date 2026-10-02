"""Offline deterministic extractor, date normalization and review logic."""

import json

import pytest

from docmaster.worker import extract

INVOICE_TEXT = """INVOICE
Vendor Name: Globex Caribbean Ltd
Invoice Number: INV-2026-00231
Invoice Date: 2026-03-09
Total: 4210.55 USD
Bill To: Harbor Authority
"""

INVOICE_SCHEMA = {
    "doc_type": "invoice",
    "fields": [
        {"name": "vendor_name", "type": "text", "required": True, "description": "vendor"},
        {"name": "invoice_number", "type": "identifier", "required": True, "description": "num"},
        {"name": "invoice_date", "type": "date", "required": True, "description": "date"},
        {"name": "total_amount", "type": "number", "required": True, "description": "total"},
        {"name": "bill_to", "type": "text", "required": False, "description": "bill to"},
    ],
}


def test_normalize_date_formats():
    assert extract._normalize_date("Registered 2026-03-09 at") == "2026-03-09"
    assert extract._normalize_date("March 9, 2026") == "2026-03-09"
    assert extract._normalize_date("09 March 2026") == "2026-03-09"


def test_build_user_prompt_lists_fields():
    prompt = extract.build_user_prompt("invoice", INVOICE_TEXT, INVOICE_SCHEMA)
    assert "vendor_name" in prompt and "invoice_number" in prompt
    assert "Globex Caribbean Ltd" in prompt


def test_offline_extract_invoice():
    order = {f["name"]: i for i, f in enumerate(INVOICE_SCHEMA["fields"])}
    result = extract._offline_extract("invoice", INVOICE_TEXT, INVOICE_SCHEMA, order)
    values = {f.field_name: f.field_value for f in result.fields}
    assert values["vendor_name"] == "Globex Caribbean Ltd"
    assert values["invoice_number"] == "INV-2026-00231"
    assert values["invoice_date"] == "2026-03-09"
    assert values["total_amount"] == "4210.55"
    assert values["bill_to"] == "Harbor Authority"


def test_finalize_flags_review_when_required_field_missing():
    order = {f["name"]: i for i, f in enumerate(INVOICE_SCHEMA["fields"])}
    result = extract._offline_extract("invoice", "nothing useful here", INVOICE_SCHEMA, order)
    extract._finalize(result, INVOICE_SCHEMA, review_threshold=75)
    assert result.needs_review is True


@pytest.mark.asyncio
async def test_extract_offline_endtoend():
    # Ollama is not running in unit tests → extract() uses the offline path.
    result = await extract.extract(
        doc_type="invoice",
        ocr_text=INVOICE_TEXT,
        schema=INVOICE_SCHEMA,
        review_threshold=75,
        primary_model="llama3.1:8b-q4_K_M",
    )
    assert result.engine == "offline-extractor"
    assert len(result.fields) == len(INVOICE_SCHEMA["fields"])
    # A required field extracted at < 75% must route the doc to review.
    assert result.needs_review is True


def test_full_text_only_schema():
    schema = {"doc_type": "unknown", "full_text_only": True,
              "fields": [{"name": "content", "type": "text", "required": True, "description": "all"}]}
    result = extract._offline_extract("unknown", "Some free text body.", schema, {"content": 0})
    assert result.fields[0].field_name == "content"
    assert "Some free text body." in result.fields[0].field_value
