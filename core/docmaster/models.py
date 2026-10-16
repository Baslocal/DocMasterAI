"""Pydantic request/response models for the DocMaster API.

Validation here is the first line of the "never expose raw errors" rule: a
malformed body produces a 422 that the exception handler renders as a DM_4026
error payload, never a stack trace.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from .enums import DOCUMENT_STATUSES, JOB_PRIORITIES, OPERATOR_ROLES


# --- Auth / vault ----------------------------------------------------------
class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: str
    operator: dict[str, Any]


class SettingsPatch(BaseModel):
    # Arbitrary key/value updates; the service validates keys against the
    # existing config rows and handles encryption transparently.
    values: dict[str, Any]


class OperatorCreate(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=8, max_length=256)
    role: Literal[OPERATOR_ROLES] = "reviewer"  # type: ignore[valid-type]


class OperatorUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=256)
    password: Optional[str] = Field(default=None, min_length=8, max_length=256)
    role: Optional[str] = None
    is_active: Optional[bool] = None


class LicenseActivateRequest(BaseModel):
    license_key: str = Field(min_length=1)


class SetupRequest(BaseModel):
    """First-boot wizard completion payload."""

    admin_username: str = Field(min_length=1, max_length=128)
    admin_display_name: str = Field(min_length=1, max_length=256)
    admin_password: str = Field(min_length=8, max_length=256)
    appliance_name: Optional[str] = None
    admin_email: Optional[str] = None
    license_key: Optional[str] = None
    recovery_passphrase: Optional[str] = None
    settings: dict[str, Any] = Field(default_factory=dict)


# --- Core documents --------------------------------------------------------
class CorrectionItem(BaseModel):
    field_name: str
    field_value: Optional[str] = None


class CorrectionsRequest(BaseModel):
    corrections: list[CorrectionItem] = Field(min_length=1)


class StatusPatch(BaseModel):
    status: Literal[DOCUMENT_STATUSES] = "complete"  # type: ignore[valid-type]


class ExportRequest(BaseModel):
    format: Literal["json", "csv", "pdf", "xlsx", "md", "docx"] = "json"


class BodySaveRequest(BaseModel):
    markdown: str = Field(max_length=5_000_000)


class BodyExportRequest(BaseModel):
    markdown: str = Field(max_length=5_000_000)
    format: Literal["md", "docx", "pdf", "txt"] = "md"
    filename: str = Field(default="document", max_length=200)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1024)
    limit: int = Field(default=20, ge=1, le=100)
    mode: Literal["semantic", "keyword", "hybrid"] = "hybrid"


# --- Flux / pipeline -------------------------------------------------------
class RequeueRequest(BaseModel):
    document_id: str
    priority: Literal[JOB_PRIORITIES] = "high"  # type: ignore[valid-type]


# --- Mind / LLM ------------------------------------------------------------
class InferRequest(BaseModel):
    prompt: str = Field(min_length=1)
    model: Optional[str] = None
    temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    format_json: bool = False


class TransformRequest(BaseModel):
    """AI-assisted edit: apply an instruction to a block of text."""

    text: str = Field(min_length=1, max_length=200_000)
    instruction: str = Field(min_length=1, max_length=2_000)
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)


# --- Bridge / connectors ---------------------------------------------------
class ConnectorPatch(BaseModel):
    is_enabled: Optional[bool] = None
    config: Optional[dict[str, Any]] = None


# --- Insights (v1.1) -------------------------------------------------------
class NLQueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1024)


class ReportRequest(BaseModel):
    report_type: Literal["volume", "entities", "anomalies", "summary"] = "summary"
    format: Literal["pdf", "csv", "xlsx"] = "pdf"
    params: dict[str, Any] = Field(default_factory=dict)
