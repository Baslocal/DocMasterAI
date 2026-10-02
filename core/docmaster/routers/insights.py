"""/dm/insights (v1.1) — analytics overview, trends, entities, anomalies,
natural-language query and reports."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from ..deps import CurrentOperator, get_current_operator, require_role
from ..insights import service as insights
from ..models import NLQueryRequest, ReportRequest

router = APIRouter(prefix="/dm/insights", tags=["insights"])


@router.get("/overview")
async def overview(operator: CurrentOperator = Depends(get_current_operator)):
    return await insights.overview()


@router.get("/trends")
async def trends(
    bucket_size: str = Query("day"),
    limit: int = Query(30, ge=1, le=365),
    operator: CurrentOperator = Depends(get_current_operator),
):
    return await insights.trends(bucket_size, limit)


@router.get("/entities")
async def entities(
    limit: int = Query(50, ge=1, le=500),
    entity_type: Optional[str] = None,
    operator: CurrentOperator = Depends(get_current_operator),
):
    return await insights.entities(limit, entity_type)


@router.get("/entities/{entity_id}")
async def entity_detail(
    entity_id: str, operator: CurrentOperator = Depends(get_current_operator)
):
    return await insights.entity_detail(entity_id)


@router.get("/anomalies")
async def anomalies(
    severity: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
    operator: CurrentOperator = Depends(get_current_operator),
):
    return await insights.anomalies(severity, limit)


@router.post("/anomalies/{anomaly_id}/acknowledge")
async def acknowledge(
    anomaly_id: str, operator: CurrentOperator = Depends(require_role("operator"))
):
    return await insights.acknowledge_anomaly(anomaly_id, operator.id)


@router.post("/query")
async def nl_query(
    body: NLQueryRequest, operator: CurrentOperator = Depends(get_current_operator)
):
    return await insights.nl_query(body.query)


@router.get("/reports")
async def list_reports(operator: CurrentOperator = Depends(get_current_operator)):
    return await insights.list_reports()


@router.post("/reports")
async def generate_report(
    body: ReportRequest, operator: CurrentOperator = Depends(require_role("operator"))
):
    return await insights.generate_report(body.report_type, body.format, body.params, operator.id)


@router.get("/reports/{report_id}/download")
async def download_report(
    report_id: str, operator: CurrentOperator = Depends(get_current_operator)
):
    content, media_type, filename = await insights.get_report_file(report_id)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
