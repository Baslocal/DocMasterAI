"""FastAPI dependencies — authentication and role-based authorization."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import Depends, Request

from .enums import ROLE_RANK
from .errors import DMError
from .security import decode_access_token


class CurrentOperator:
    """Lightweight principal extracted from a validated JWT."""

    def __init__(self, claims: dict[str, Any]) -> None:
        self.id: str = claims.get("sub", "")
        self.username: str = claims.get("username", "")
        self.role: str = claims.get("role", "readonly")
        self.claims = claims

    def has_role(self, minimum: str) -> bool:
        return ROLE_RANK.get(self.role, -1) >= ROLE_RANK.get(minimum, 99)


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization") or request.headers.get("Authorization")
    if not header or not header.lower().startswith("bearer "):
        raise DMError("DM_4002")
    return header.split(" ", 1)[1].strip()


async def get_current_operator(request: Request) -> CurrentOperator:
    """Validate the Bearer token and return the current operator."""
    token = _bearer_token(request)
    claims = decode_access_token(token)
    operator = CurrentOperator(claims)
    request.state.operator = operator
    return operator


def require_role(minimum: str) -> Callable:
    """Dependency factory enforcing a minimum role rank."""

    async def _checker(
        operator: CurrentOperator = Depends(get_current_operator),
    ) -> CurrentOperator:
        if not operator.has_role(minimum):
            raise DMError("DM_4005")
        return operator

    return _checker
