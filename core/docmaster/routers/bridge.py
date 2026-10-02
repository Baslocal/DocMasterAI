"""/dm/bridge — external connector management."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from ..deps import CurrentOperator, get_current_operator, require_role
from ..models import ConnectorPatch
from ..services import connectors

router = APIRouter(prefix="/dm/bridge", tags=["bridge"])


@router.get("/connectors")
async def list_connectors(operator: CurrentOperator = Depends(get_current_operator)):
    return {"connectors": await connectors.list_connectors()}


@router.patch("/connectors/{name}")
async def patch_connector(
    name: str,
    body: ConnectorPatch,
    operator: CurrentOperator = Depends(require_role("admin")),
):
    return await connectors.patch_connector(
        name, is_enabled=body.is_enabled, config=body.config, operator_id=operator.id
    )


@router.post("/connectors/{name}/test")
async def test_connector(
    name: str, operator: CurrentOperator = Depends(require_role("operator"))
):
    return await connectors.test_connector(name)


@router.post("/connectors/{name}/sync")
async def sync_connector(
    name: str, operator: CurrentOperator = Depends(require_role("operator"))
):
    return await connectors.sync_connector(name, operator.id)
