"""/dm/core — documents, corrections, status, search, stats."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from ..deps import CurrentOperator, get_current_operator, require_role
from ..models import (
    BodyExportRequest,
    BodySaveRequest,
    CorrectionsRequest,
    ExportRequest,
    SearchRequest,
    StatusPatch,
)
from ..services import documents

router = APIRouter(prefix="/dm/core", tags=["core"])


@router.get("/documents")
async def list_documents(
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=200),
    status: Optional[str] = None,
    doc_type: Optional[str] = None,
    search: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    operator: CurrentOperator = Depends(get_current_operator),
):
    return await documents.list_documents(
        page=page,
        limit=limit,
        status=status,
        doc_type=doc_type,
        search=search,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/stats")
async def stats(operator: CurrentOperator = Depends(get_current_operator)):
    return await documents.dashboard_stats()


@router.post("/search")
async def search(body: SearchRequest, operator: CurrentOperator = Depends(get_current_operator)):
    return await documents.search(body.query, body.limit, body.mode)


@router.get("/documents/{document_id}")
async def get_document(
    document_id: str, operator: CurrentOperator = Depends(get_current_operator)
):
    return await documents.get_document(document_id)


@router.get("/documents/{document_id}/markdown")
async def get_markdown(
    document_id: str, operator: CurrentOperator = Depends(get_current_operator)
):
    return await documents.get_markdown(document_id)


@router.put("/documents/{document_id}/body")
async def save_body(
    document_id: str,
    body: BodySaveRequest,
    operator: CurrentOperator = Depends(require_role("reviewer")),
):
    return await documents.save_body(document_id, body.markdown, operator.id)


@router.post("/export-body")
async def export_body(
    body: BodyExportRequest,
    operator: CurrentOperator = Depends(require_role("operator")),
):
    """Export arbitrary Markdown (drag-and-drop convert output or editor
    content not tied to a stored document) to md/docx/pdf/txt."""
    content, media_type, filename = await documents.export_body(
        body.markdown, body.format, body.filename
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/documents/{document_id}/corrections")
async def save_corrections(
    document_id: str,
    body: CorrectionsRequest,
    operator: CurrentOperator = Depends(require_role("reviewer")),
):
    return await documents.save_corrections(
        document_id, [c.model_dump() for c in body.corrections], operator.id
    )


@router.patch("/documents/{document_id}/status")
async def update_status(
    document_id: str,
    body: StatusPatch,
    operator: CurrentOperator = Depends(require_role("reviewer")),
):
    return await documents.update_status(document_id, body.status, operator.id)


@router.post("/documents/{document_id}/export")
async def export_document(
    document_id: str,
    body: ExportRequest,
    operator: CurrentOperator = Depends(require_role("operator")),
):
    content, media_type, filename = await documents.export_document(
        document_id, body.format, operator.id
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
