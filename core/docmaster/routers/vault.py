"""/dm/vault — auth, settings, operators, license, first-boot setup."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..deps import CurrentOperator, get_current_operator, require_role
from ..errors import DMError
from ..models import (
    LicenseActivateRequest,
    LoginRequest,
    OperatorCreate,
    OperatorUpdate,
    SettingsPatch,
    SetupRequest,
)
from ..services import auth_service, config_store, license_service

router = APIRouter(prefix="/dm/vault", tags=["vault"])


def _client_ip(request: Request) -> str | None:
    if request.client:
        return request.client.host
    return request.headers.get("x-forwarded-for")


# --- Auth (no auth required for login) -------------------------------------
@router.post("/auth/login")
async def login(body: LoginRequest, request: Request):
    return await auth_service.login(
        body.username,
        body.password,
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post("/auth/logout")
async def logout(operator: CurrentOperator = Depends(get_current_operator)):
    # Tokens are stateless; logout is a client-side discard. Recorded for audit.
    from ..services import audit

    await audit.record_action(
        action="auth.logout",
        resource_type="operator",
        resource_id=operator.id,
        operator_id=operator.id,
    )
    return {"ok": True}


@router.get("/auth/me")
async def me(operator: CurrentOperator = Depends(get_current_operator)):
    return {"id": operator.id, "username": operator.username, "role": operator.role}


# --- Setup wizard (first boot) ---------------------------------------------
@router.get("/setup/status")
async def setup_status():
    complete = await config_store.is_setup_complete()
    return {"setup_complete": complete}


@router.post("/setup")
async def complete_setup(body: SetupRequest):
    # Allowed without auth only while setup is incomplete.
    return await auth_service.complete_setup(body.model_dump())


# --- Settings --------------------------------------------------------------
@router.get("/settings")
async def get_settings(operator: CurrentOperator = Depends(require_role("operator"))):
    return {"settings": await config_store.get_all(mask_secrets=True)}


@router.patch("/settings")
async def patch_settings(
    body: SettingsPatch, operator: CurrentOperator = Depends(require_role("admin"))
):
    updated = await config_store.set_values(body.values, operator.id)
    return {"updated": updated}


# --- Operators -------------------------------------------------------------
@router.get("/operators")
async def list_operators(operator: CurrentOperator = Depends(require_role("admin"))):
    return {"operators": await auth_service.list_operators()}


@router.post("/operators")
async def create_operator(
    body: OperatorCreate, operator: CurrentOperator = Depends(require_role("admin"))
):
    return await auth_service.create_operator(
        username=body.username,
        display_name=body.display_name,
        password=body.password,
        role=body.role,
        created_by=operator.id,
    )


@router.patch("/operators/{operator_id}")
async def update_operator(
    operator_id: str,
    body: OperatorUpdate,
    operator: CurrentOperator = Depends(require_role("admin")),
):
    return await auth_service.update_operator(
        operator_id,
        display_name=body.display_name,
        password=body.password,
        role=body.role,
        is_active=body.is_active,
        actor_id=operator.id,
    )


# --- License ---------------------------------------------------------------
@router.get("/license")
async def get_license(operator: CurrentOperator = Depends(get_current_operator)):
    return await license_service.get_state()


@router.post("/license/activate")
async def activate_license(
    body: LicenseActivateRequest,
    operator: CurrentOperator = Depends(require_role("admin")),
):
    return await license_service.activate(body.license_key, operator_id=operator.id)
