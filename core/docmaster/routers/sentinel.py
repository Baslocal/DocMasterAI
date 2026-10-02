"""/dm/sentinel — health (no auth), diagnostics, logs, live log stream."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect

from ..deps import CurrentOperator, get_current_operator, require_role
from ..logging_setup import get_logger
from ..security import decode_access_token
from ..services import sentinel

router = APIRouter(prefix="/dm/sentinel", tags=["sentinel"])
_log = get_logger("docmaster.sentinel_router")


@router.get("/health")
async def health():
    # No auth required (Section 3). Safe to expose — contains no secrets.
    return await sentinel.health(persist=False)


@router.post("/diagnostics")
async def diagnostics(operator: CurrentOperator = Depends(require_role("operator"))):
    return await sentinel.diagnostics()


@router.get("/logs")
async def logs(
    limit: int = Query(100, ge=1, le=500),
    operator: CurrentOperator = Depends(require_role("operator")),
):
    return await sentinel.recent_logs(limit)


@router.websocket("/logs/stream")
async def logs_stream(websocket: WebSocket):
    """Live log stream. Authenticated via a ``token`` query parameter since
    browsers cannot set Authorization headers on WebSocket connections."""
    token = websocket.query_params.get("token", "")
    try:
        decode_access_token(token)
    except Exception:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    last_ts = None
    try:
        while True:
            data = await sentinel.recent_logs(20)
            entries = data["entries"]
            # Emit only entries newer than the last sent timestamp.
            fresh = [e for e in entries if last_ts is None or e["ts"] > last_ts]
            if fresh:
                last_ts = entries[0]["ts"]
                for entry in reversed(fresh):
                    await websocket.send_json(entry)
            await asyncio.sleep(3)
    except WebSocketDisconnect:
        return
    except Exception as exc:  # pragma: no cover - defensive
        _log.warning("log_stream_error", error=str(exc))
        await websocket.close()
