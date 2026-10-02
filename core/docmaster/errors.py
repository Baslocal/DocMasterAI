"""DocMaster error codes and the application exception type.

STRICT RULE 8: Error codes use the ``DM_`` prefix. Raw stack traces are never
exposed to the UI or API responses — the API layer catches :class:`DMError`
and serializes ``{"error_code": ..., "message": ...}`` only. Full detail is
written to the structured log, never to the client.
"""

from __future__ import annotations

from typing import Any


# ---------------------------------------------------------------------------
# Error code registry. 4xxx = client/validation, 5xxx = server/internal.
# Keep these stable — they are referenced by the UI and the audit log.
# ---------------------------------------------------------------------------
DM_ERRORS: dict[str, tuple[int, str]] = {
    # --- Auth / vault (40xx) ---
    "DM_4001": (401, "Invalid credentials"),
    "DM_4002": (401, "Authentication token missing or malformed"),
    "DM_4003": (401, "Authentication token expired"),
    "DM_4004": (401, "Authentication token invalid"),
    "DM_4005": (403, "Insufficient role for this operation"),
    "DM_4006": (403, "Operator account is disabled"),
    # --- Resource / request (402x) ---
    "DM_4021": (404, "Resource not found"),
    "DM_4022": (400, "Malformed request body"),
    "DM_4023": (409, "Resource already exists"),
    "DM_4024": (413, "Uploaded file exceeds the configured maximum size"),
    "DM_4025": (415, "Unsupported media type"),
    "DM_4026": (422, "Request failed validation"),
    "DM_4027": (409, "Invalid status transition"),
    "DM_4028": (400, "Setup has not been completed"),
    "DM_4029": (400, "Setup has already been completed"),
    # --- Licensing (403x) ---
    "DM_4031": (402, "No active license"),
    "DM_4032": (402, "License expired"),
    "DM_4033": (400, "License key signature invalid"),
    "DM_4034": (400, "License hardware fingerprint mismatch"),
    # --- Server / internal (50xx) ---
    "DM_5001": (500, "Internal server error"),
    "DM_5002": (503, "Database unavailable"),
    "DM_5003": (503, "Queue (Redis) unavailable"),
    "DM_5004": (503, "LLM runtime (Ollama) unavailable"),
    "DM_5005": (500, "Configuration vault decryption failed"),
    "DM_5006": (500, "OCR pipeline error"),
    "DM_5007": (503, "Connector unavailable"),
    "DM_5008": (501, "Feature not available in this build"),
}


class DMError(Exception):
    """Application error carrying a stable ``DM_`` code.

    The ``detail`` field is for the structured log only and is never returned
    to API clients.
    """

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        detail: str | None = None,
        http_status: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        status, default_message = DM_ERRORS.get(code, (500, "Internal server error"))
        self.code = code
        self.message = message or default_message
        self.http_status = http_status or status
        self.detail = detail
        self.extra = extra or {}
        super().__init__(f"{code}: {self.message}")

    def to_response(self) -> dict[str, Any]:
        """Client-safe representation. Never includes ``detail``."""
        body: dict[str, Any] = {"error_code": self.code, "message": self.message}
        if self.extra:
            body.update(self.extra)
        return body
