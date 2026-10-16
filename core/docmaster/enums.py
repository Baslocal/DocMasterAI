"""Fixed enum values (STRICT RULE 10).

These strings are stored verbatim in the database and MUST match the CSS class
names in the UI exactly. Do not translate or alias them at the data layer — the
API serialization layer maps ``review`` to the display label "Needs Review".
"""

from __future__ import annotations

# dm_core.document_type
DOCUMENT_TYPES = ("deed", "invoice", "form", "handwritten", "table", "mixed", "unknown")

# dm_core.document_status
DOCUMENT_STATUSES = ("queued", "processing", "complete", "review", "failed")

# dm_core.ingest_channel
INGEST_CHANNELS = (
    "filesystem",
    "smb",
    "api",
    "email",
    "fax",
    "google_drive",
    "onedrive",
    "dropbox",
    "sftp",
    "webhook",
)

# dm_core.event_type
EVENT_TYPES = (
    "ingested",
    "queued",
    "processing_started",
    "ocr_complete",
    "extraction_complete",
    "flagged_for_review",
    "correction_saved",
    "marked_complete",
    "failed",
    "retried",
    "exported",
)

# dm_flux.job_priority / dm_flux.job_status
JOB_PRIORITIES = ("high", "normal", "low")
JOB_STATUSES = ("queued", "processing", "complete", "failed", "cancelled")

# dm_vault.operator_role
OPERATOR_ROLES = ("admin", "operator", "reviewer", "readonly")

# Active chat-model provider selector (system_config key ``llm_provider``).
# ``ollama`` is the local, air-gapped default. ``claude_oauth`` and
# ``claude_api`` are opt-in cloud providers that only ever activate when
# ``claude_allow_egress`` is explicitly set to true (they break the air-gap by
# design). These are NOT database enum types — they validate the config value
# and drive the Settings UI dropdown only.
LLM_PROVIDERS = ("ollama", "claude_oauth", "claude_api")

# UI label mapping (serialization layer only).
STATUS_LABELS = {
    "queued": "Queued",
    "processing": "Processing",
    "complete": "Complete",
    "review": "Needs Review",
    "failed": "Failed",
}

# Role capability tiers used by the authorization dependency.
ROLE_RANK = {"readonly": 0, "reviewer": 1, "operator": 2, "admin": 3}


def status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status)
