"""Heuristic classifier routing (used when the ONNX model is absent)."""

from docmaster.worker import classify


def test_classifies_invoice_from_keywords():
    text = "INVOICE\nBill To: Acme\nSubtotal: 10\nTax: 1\nTotal: 11\nAmount Due: 11"
    c = classify._classify_heuristic(text, "invoice_feb.pdf")
    assert c.doc_type == "invoice"
    assert c.confidence >= 0.6
    assert c.recommended_engine == "tesseract"


def test_classifies_deed_from_keywords():
    text = "LAND REGISTRY DEED\nGrantor: John\nGrantee: Jane\nParcel: LOT-1\nPlot number: 42"
    c = classify._classify_heuristic(text, "deed_034.pdf")
    assert c.doc_type == "deed"


def test_low_signal_is_unknown():
    c = classify._classify_heuristic("", "scan.pdf")
    assert c.doc_type in ("unknown", "handwritten")
    assert c.doc_type == "unknown" or c.is_handwritten


def test_table_routes_to_paddle():
    text = "Report\nQty Unit Price Line Item\n1 2 3"
    c = classify._classify_heuristic(text, "data.pdf")
    assert c.has_table is True
    assert c.recommended_engine == "paddle"
