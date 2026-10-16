"""/dm/flux — upload (push), queue view, job control."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile

from ..deps import CurrentOperator, get_current_operator, require_role
from ..models import RequeueRequest
from ..services import flux_service, ingest
from ..worker import convert

router = APIRouter(prefix="/dm/flux", tags=["flux"])


@router.post("/push")
async def push(
    file: UploadFile = File(...),
    priority: str = Form("normal"),
    instruction: Optional[str] = Form(None),
    source_channel: str = Form("api"),
    operator: CurrentOperator = Depends(require_role("operator")),
):
    content = await file.read()
    return await ingest.ingest_bytes(
        content=content,
        original_name=file.filename or "upload.bin",
        mime_type=file.content_type or "application/octet-stream",
        source_channel=source_channel,
        priority=priority,
        instruction=instruction,
        operator_id=operator.id,
    )


@router.post("/convert")
async def convert_to_markdown(
    file: UploadFile = File(...),
    operator: CurrentOperator = Depends(require_role("operator")),
):
    """Synchronous drag-and-drop conversion: upload a document, get Markdown
    back immediately. Nothing is stored — this is the instant preview/edit path
    that complements the queued /push ingest."""
    content = await file.read()
    return await convert.convert_bytes(
        content=content,
        original_name=file.filename or "document.pdf",
        mime_type=file.content_type or "application/octet-stream",
    )


@router.get("/queue")
async def queue(
    limit: int = Query(50, ge=1, le=200),
    operator: CurrentOperator = Depends(get_current_operator),
):
    return await flux_service.queue_view(limit)


@router.post("/requeue")
async def requeue(
    body: RequeueRequest, operator: CurrentOperator = Depends(require_role("operator"))
):
    return await flux_service.requeue_document(body.document_id, body.priority, operator.id)


@router.get("/job/{job_id}")
async def job_detail(
    job_id: str, operator: CurrentOperator = Depends(get_current_operator)
):
    return await flux_service.get_job(job_id)


@router.post("/job/{job_id}/retry")
async def retry_job(
    job_id: str, operator: CurrentOperator = Depends(require_role("operator"))
):
    return await flux_service.retry_job(job_id, operator.id)


@router.delete("/job/{job_id}")
async def cancel_job(
    job_id: str, operator: CurrentOperator = Depends(require_role("operator"))
):
    return await flux_service.cancel_job(job_id, operator.id)
