"""Operator authentication, account management and first-boot setup."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from .. import db
from ..enums import OPERATOR_ROLES
from ..errors import DMError
from ..logging_setup import get_logger
from ..security import create_access_token, hash_password, verify_password
from . import audit, config_store

_log = get_logger("docmaster.auth")


def _iso(dt: Any) -> Optional[str]:
    return dt.astimezone(timezone.utc).isoformat() if dt is not None else None


def _operator_public(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "is_active": row["is_active"],
        "last_login_at": _iso(row["last_login_at"]),
        "created_at": _iso(row["created_at"]),
    }


async def login(username: str, password: str, *, ip: Optional[str], user_agent: Optional[str]) -> dict[str, Any]:
    row = await db.fetchrow(
        """
        SELECT id, username, display_name, password_hash, role, is_active,
               last_login_at, created_at
        FROM dm_vault.operators WHERE username = $1
        """,
        username,
    )
    if row is None or not verify_password(password, row["password_hash"]):
        await audit.record_action(
            action="auth.login_failed",
            resource_type="operator",
            resource_id=username,
            ip_address=ip,
            user_agent=user_agent,
        )
        raise DMError("DM_4001")
    if not row["is_active"]:
        raise DMError("DM_4006")

    await db.execute(
        "UPDATE dm_vault.operators SET last_login_at = NOW() WHERE id = $1", row["id"]
    )

    session_minutes = await config_store.get_int("session_timeout_minutes", 60)
    token, expires_at = create_access_token(
        operator_id=str(row["id"]),
        username=row["username"],
        role=row["role"],
        expires_minutes=session_minutes,
    )
    await audit.record_action(
        action="auth.login",
        resource_type="operator",
        resource_id=str(row["id"]),
        operator_id=str(row["id"]),
        ip_address=ip,
        user_agent=user_agent,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at.astimezone(timezone.utc).isoformat(),
        "operator": _operator_public(row),
    }


async def list_operators() -> list[dict[str, Any]]:
    rows = await db.fetch(
        """
        SELECT id, username, display_name, password_hash, role, is_active,
               last_login_at, created_at
        FROM dm_vault.operators ORDER BY created_at
        """
    )
    return [_operator_public(r) for r in rows]


async def create_operator(
    *, username: str, display_name: str, password: str, role: str, created_by: Optional[str]
) -> dict[str, Any]:
    if role not in OPERATOR_ROLES:
        raise DMError("DM_4026", detail=f"invalid role {role}")
    exists = await db.fetchval(
        "SELECT 1 FROM dm_vault.operators WHERE username = $1", username
    )
    if exists:
        raise DMError("DM_4023", detail="username already exists")
    row = await db.fetchrow(
        """
        INSERT INTO dm_vault.operators
            (username, display_name, password_hash, role, created_by)
        VALUES ($1,$2,$3,$4,$5)
        RETURNING id, username, display_name, role, is_active, last_login_at, created_at
        """,
        username,
        display_name,
        hash_password(password),
        role,
        created_by,
    )
    await audit.record_action(
        action="operator.create",
        resource_type="operator",
        resource_id=str(row["id"]),
        operator_id=created_by,
        detail={"username": username, "role": role},
    )
    return _operator_public(row)


async def update_operator(
    operator_id: str,
    *,
    display_name: Optional[str],
    password: Optional[str],
    role: Optional[str],
    is_active: Optional[bool],
    actor_id: Optional[str],
) -> dict[str, Any]:
    current = await db.fetchrow(
        "SELECT id FROM dm_vault.operators WHERE id = $1", operator_id
    )
    if current is None:
        raise DMError("DM_4021")
    if role is not None and role not in OPERATOR_ROLES:
        raise DMError("DM_4026", detail=f"invalid role {role}")

    sets: list[str] = []
    args: list[Any] = []

    def add(col: str, val: Any) -> None:
        args.append(val)
        sets.append(f"{col} = ${len(args)}")

    if display_name is not None:
        add("display_name", display_name)
    if password is not None:
        add("password_hash", hash_password(password))
    if role is not None:
        add("role", role)
    if is_active is not None:
        add("is_active", is_active)
    if not sets:
        raise DMError("DM_4026", detail="no fields to update")

    args.append(operator_id)
    row = await db.fetchrow(
        f"""
        UPDATE dm_vault.operators SET {', '.join(sets)}
        WHERE id = ${len(args)}
        RETURNING id, username, display_name, role, is_active, last_login_at, created_at
        """,
        *args,
    )
    await audit.record_action(
        action="operator.update",
        resource_type="operator",
        resource_id=operator_id,
        operator_id=actor_id,
    )
    return _operator_public(row)


async def complete_setup(payload: dict[str, Any]) -> dict[str, Any]:
    """First-boot wizard completion. Creates the initial admin operator, stores
    base settings, optionally activates a license, and sets setup_complete."""
    if await config_store.is_setup_complete():
        raise DMError("DM_4029")

    admin = await create_operator(
        username=payload["admin_username"],
        display_name=payload["admin_display_name"],
        password=payload["admin_password"],
        role="admin",
        created_by=None,
    )

    settings: dict[str, Any] = dict(payload.get("settings") or {})
    if payload.get("appliance_name"):
        settings["appliance_name"] = payload["appliance_name"]
    if payload.get("admin_email"):
        settings["admin_email"] = payload["admin_email"]
    if settings:
        await config_store.set_values(settings, admin["id"])

    license_state: Optional[dict[str, Any]] = None
    if payload.get("license_key"):
        from . import license_service

        license_state = await license_service.activate(
            payload["license_key"], operator_id=admin["id"]
        )

    await config_store.set_values({"setup_complete": "true"}, admin["id"])
    await audit.record_action(
        action="system.setup_complete",
        resource_type="system",
        resource_id="appliance",
        operator_id=admin["id"],
    )

    session_minutes = await config_store.get_int("session_timeout_minutes", 60)
    token, expires_at = create_access_token(
        operator_id=admin["id"],
        username=admin["username"],
        role="admin",
        expires_minutes=session_minutes,
    )
    _log.info("setup_complete", admin=admin["username"])
    return {
        "setup_complete": True,
        "operator": admin,
        "license": license_state,
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at.astimezone(timezone.utc).isoformat(),
    }
