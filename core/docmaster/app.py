"""dm-core — FastAPI application factory.

Mounts every /dm/ router, adds the mandatory X-DM-* response headers, serves
the compiled static UI from ``www/`` with SPA fallback, and maps every
:class:`DMError` to a client-safe JSON body (never a raw stack trace —
STRICT RULE 8). Timestamps everywhere are UTC (STRICT RULE 11).
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import get_config
from .db import close_pool, create_pool
from .errors import DMError
from .logging_setup import configure_logging, get_logger
from .redis_client import close_client, get_client
from .routers import bridge, core, flux, insights, mind, sentinel, vault

_log = get_logger("docmaster.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_config()
    configure_logging(cfg.log_level, service="dm-core")
    _log.info("dm_core_starting", version=cfg.version, build=cfg.build, node=cfg.node)
    await create_pool(cfg)
    # Warm the Redis client (non-fatal if the queue is briefly unavailable).
    try:
        await get_client()
    except Exception as exc:  # pragma: no cover - startup resilience
        _log.warning("redis_warm_failed", error=str(exc))
    yield
    await close_pool()
    await close_client()
    _log.info("dm_core_stopped")


def create_app() -> FastAPI:
    cfg = get_config()
    app = FastAPI(
        title="DocMaster",
        description="Document Intelligence Appliance — /dm/ API",
        version=cfg.version,
        lifespan=lifespan,
        docs_url="/dm/docs",
        openapi_url="/dm/openapi.json",
        redoc_url=None,
    )

    # --- Mandatory response headers (Section 3) ---------------------------
    @app.middleware("http")
    async def dm_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-DM-Build"] = cfg.build
        response.headers["X-DM-Node"] = cfg.node
        response.headers["X-DM-Version"] = cfg.version
        return response

    # --- Exception handlers ------------------------------------------------
    @app.exception_handler(DMError)
    async def dm_error_handler(request: Request, exc: DMError):
        if exc.http_status >= 500:
            _log.error("dm_error", code=exc.code, detail=exc.detail, path=request.url.path)
        else:
            _log.info("dm_error", code=exc.code, path=request.url.path)
        return JSONResponse(status_code=exc.http_status, content=exc.to_response())

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "error_code": "DM_4026",
                "message": "Request failed validation",
                "errors": [
                    {"loc": list(e.get("loc", [])), "msg": e.get("msg")}
                    for e in exc.errors()
                ],
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception):
        # Never leak internals to the client (RULE 8).
        _log.error("unhandled_exception", error=str(exc), path=request.url.path, exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"error_code": "DM_5001", "message": "Internal server error"},
        )

    # --- Routers -----------------------------------------------------------
    for module in (vault, core, flux, mind, bridge, sentinel, insights):
        app.include_router(module.router)

    # --- Static UI (compiled bundle, zero CDN) -----------------------------
    www = Path(cfg.www_dir)
    assets_dir = www / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    index_file = www / "index.html"

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"ok": True, "service": "dm-core", "version": cfg.version}

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        # /dm/* routes are registered above and take precedence. Everything
        # else serves a real file if present, otherwise the SPA entrypoint.
        if full_path.startswith("dm/"):
            return JSONResponse(
                status_code=404,
                content={"error_code": "DM_4021", "message": "Resource not found"},
            )
        candidate = (www / full_path).resolve()
        try:
            if candidate.is_file() and str(candidate).startswith(str(www.resolve())):
                return FileResponse(str(candidate))
        except OSError:
            pass
        if index_file.is_file():
            return FileResponse(str(index_file))
        return JSONResponse(
            status_code=404,
            content={"error_code": "DM_4021", "message": "UI bundle not built"},
        )

    return app


app = create_app()
