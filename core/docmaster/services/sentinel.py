"""Health monitoring, diagnostics and log access (dm-sentinel).

``/dm/sentinel/health`` is the single call the UI polls every 30s for the top
bar (today's count, queue depth, review count, avg confidence) and the health
page component cards. It requires no auth (Section 3).
"""

from __future__ import annotations

import shutil
import time
from datetime import datetime, timezone
from typing import Any

from .. import db
from ..config import get_config
from ..logging_setup import get_logger
from ..mind import ollama_client
from ..redis_client import queue_depths
from .. import redis_client

_log = get_logger("docmaster.sentinel")


def _overall(components: dict[str, dict[str, Any]]) -> str:
    statuses = [c.get("status", "ok") for c in components.values()]
    if "critical" in statuses:
        return "critical"
    if "degraded" in statuses:
        return "degraded"
    return "ok"


async def health(*, persist: bool = False) -> dict[str, Any]:
    cfg = get_config()
    components: dict[str, dict[str, Any]] = {}

    # --- Database ---
    try:
        t0 = time.perf_counter()
        await db.fetchval("SELECT 1")
        latency = round((time.perf_counter() - t0) * 1000, 1)
        components["database"] = {"status": "ok", "latency_ms": latency}
    except Exception as exc:
        components["database"] = {"status": "critical", "error": str(exc)}

    # --- Redis / queue ---
    try:
        depths = await queue_depths()
        components["queue"] = {"status": "ok", "depths": depths}
    except Exception as exc:
        components["queue"] = {"status": "critical", "error": str(exc)}
        depths = {}

    # --- LLM provider (local Ollama default; cloud opt-in) ---
    try:
        from ..mind import provider_status

        mind = await provider_status()
        active_ok = mind.get("available", False)
        components["llm"] = {
            # Healthy when the ACTIVE provider is usable; still only "degraded"
            # (never critical) when it is not, because the pipeline falls back
            # to the deterministic offline path.
            "status": "ok" if active_ok else "degraded",
            "available": active_ok,
            "provider": mind.get("active_provider"),
            "configured_provider": mind.get("configured_provider"),
            "is_cloud": mind.get("is_cloud", False),
            "models": mind.get("models", []),
            "latency_ms": mind.get("latency_ms"),
            "embed_available": mind.get("embed_available", False),
        }
    except Exception as exc:
        components["llm"] = {"status": "degraded", "error": str(exc)}

    # --- Disk ---
    try:
        usage = shutil.disk_usage(cfg.data_dir if _exists(cfg.data_dir) else "/")
        pct = round(usage.used / usage.total * 100, 1)
        disk_status = "ok"
        if pct >= 90:
            disk_status = "critical"
        elif pct >= 80:
            disk_status = "degraded"
        components["disk"] = {
            "status": disk_status,
            "used_pct": pct,
            "free_gb": round(usage.free / 1e9, 1),
            "total_gb": round(usage.total / 1e9, 1),
        }
    except Exception as exc:
        components["disk"] = {"status": "degraded", "error": str(exc)}

    # --- Live stats for the top bar ---
    stats: dict[str, Any] = {}
    try:
        summary = await db.fetchrow(
            "SELECT processed_today, avg_confidence FROM dm_core.daily_summary"
        )
        indexed = await db.fetchval("SELECT COUNT(*) FROM dm_core.documents")
        review = await db.fetchval(
            "SELECT COUNT(*) FROM dm_core.documents WHERE status = 'review'"
        )
        stats = {
            "processed_today": int(summary["processed_today"] or 0) if summary else 0,
            "avg_confidence": float(summary["avg_confidence"]) if summary and summary["avg_confidence"] is not None else None,
            "documents_indexed": int(indexed or 0),
            "needs_review": int(review or 0),
            "queue_depth": sum(
                depths.get(k, 0) for k in ("high", "normal", "low")
            ) if depths else 0,
        }
    except Exception as exc:
        _log.warning("health_stats_failed", error=str(exc))

    overall = _overall(components)
    result = {
        "overall_status": overall,
        "node": cfg.node,
        "version": cfg.version,
        "build": cfg.build,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "components": components,
        "stats": stats,
    }

    if persist and components.get("database", {}).get("status") != "critical":
        try:
            await db.execute(
                """
                INSERT INTO dm_sentinel.health_snapshots
                    (overall_status, components_json, triggered_by)
                VALUES ($1, $2, $3)
                """,
                overall,
                components,
                "cron" if persist else "api",
            )
        except Exception as exc:
            _log.warning("health_snapshot_failed", error=str(exc))

    return result


def _exists(path: str) -> bool:
    import os

    return os.path.isdir(path)


async def diagnostics() -> dict[str, Any]:
    """Full diagnostic suite for /dm/sentinel/diagnostics and the health page."""
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "status": "pass" if ok else "fail", "detail": detail})

    # DB write/read cycle.
    try:
        t0 = time.perf_counter()
        val = await db.fetchval("SELECT 42")
        add("db_read", val == 42, f"{round((time.perf_counter()-t0)*1000,1)}ms")
    except Exception as exc:
        add("db_read", False, str(exc))

    # Schema presence.
    try:
        schemas = await db.fetch(
            "SELECT nspname FROM pg_namespace WHERE nspname LIKE 'dm_%'"
        )
        names = {r["nspname"] for r in schemas}
        required = {"dm_core", "dm_flux", "dm_sentinel", "dm_vault"}
        add("schemas", required.issubset(names), f"found {sorted(names)}")
    except Exception as exc:
        add("schemas", False, str(exc))

    # Extensions.
    try:
        exts = await db.fetch("SELECT extname FROM pg_extension")
        names = {r["extname"] for r in exts}
        add("extension_vector", "vector" in names)
        add("extension_pg_trgm", "pg_trgm" in names)
    except Exception as exc:
        add("extensions", False, str(exc))

    # Vault self-test.
    try:
        from ..vault_crypto import self_test

        add("vault_crypto", self_test())
    except Exception as exc:
        add("vault_crypto", False, str(exc))

    # Redis.
    try:
        ok = await redis_client.ping()
        add("redis", ok)
    except Exception as exc:
        add("redis", False, str(exc))

    # Ollama.
    try:
        available = await ollama_client.is_available()
        add("llm_runtime", available, "available" if available else "offline (degraded path active)")
    except Exception as exc:
        add("llm_runtime", False, str(exc))

    passed = sum(1 for c in checks if c["status"] == "pass")
    return {
        "checks": checks,
        "passed": passed,
        "total": len(checks),
        "ran_at": datetime.now(timezone.utc).isoformat(),
    }


async def recent_logs(limit: int = 100) -> dict[str, Any]:
    rows = await db.fetch(
        """
        SELECT logged_at, action, resource_type, resource_id, detail_json
        FROM dm_flux.audit_log
        ORDER BY logged_at DESC
        LIMIT $1
        """,
        limit,
    )
    entries = [
        {
            "ts": r["logged_at"].astimezone(timezone.utc).isoformat(),
            "action": r["action"],
            "resource_type": r["resource_type"],
            "resource_id": r["resource_id"],
            "detail": r["detail_json"],
        }
        for r in rows
    ]
    return {"entries": entries, "count": len(entries)}
