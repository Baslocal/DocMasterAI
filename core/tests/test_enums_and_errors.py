"""Enum fidelity (STRICT RULE 10) and error-code contract (STRICT RULE 8)."""

from docmaster import enums
from docmaster.errors import DM_ERRORS, DMError


def test_document_type_enum_exact():
    assert enums.DOCUMENT_TYPES == ("deed", "invoice", "form", "handwritten", "table", "mixed", "unknown")


def test_document_status_enum_exact():
    assert enums.DOCUMENT_STATUSES == ("queued", "processing", "complete", "review", "failed")


def test_review_label_mapping():
    assert enums.status_label("review") == "Needs Review"
    assert enums.status_label("complete") == "Complete"


def test_ingest_channels_cover_all_sources():
    for ch in ("filesystem", "smb", "api", "email", "fax", "google_drive", "onedrive", "dropbox", "sftp", "webhook"):
        assert ch in enums.INGEST_CHANNELS


def test_role_ranking_order():
    assert enums.ROLE_RANK["admin"] > enums.ROLE_RANK["operator"] > enums.ROLE_RANK["reviewer"] > enums.ROLE_RANK["readonly"]


def test_error_codes_use_dm_prefix():
    assert all(code.startswith("DM_") for code in DM_ERRORS)


def test_dm_error_response_hides_detail():
    err = DMError("DM_4021", detail="secret internal path /opt/docmaster/vault")
    body = err.to_response()
    assert body["error_code"] == "DM_4021"
    assert "secret" not in str(body)  # detail never leaks to the client
    assert err.http_status == 404
