"""dm-ocr-worker main loop.

Long-running process managed by dm-flux.service. BLPOPs across the priority
queues (high → normal → low), runs the five-stage pipeline per job, and
implements the Phase 3 failure hierarchy (retry → failed → dead-letter). Pings
the systemd watchdog every <25s so a hung worker is restarted.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import time
from typing import Any, Optional

from ..config import get_config
from ..db import close_pool, create_pool
from ..logging_setup import configure_logging, get_logger
from ..redis_client import (
    QUEUE_DEADLETTER,
    QUEUE_FAILED,
    WORKER_QUEUES,
    build_client,
)
from ..services import audit
from . import pipeline
from .schemas_loader import load_all

_log = get_logger("docmaster.worker")

_shutdown = asyncio.Event()


def _sd_notify(state: str) -> None:
    """Minimal sd_notify (no external dependency). No-op when not under systemd."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(state.encode(), addr)
    except OSError:
        pass


async def _handle_job(client, raw: str, worker_id: str) -> None:
    try:
        payload: dict[str, Any] = json.loads(raw)
    except json.JSONDecodeError:
        _log.error("job_payload_invalid", raw=raw[:200])
        return

    job_id = payload.get("job_id")
    document_id = payload.get("document_id")
    if not job_id:
        return

    # Skip jobs cancelled while queued.
    from .. import db

    status = await db.fetchval("SELECT status FROM dm_flux.jobs WHERE id = $1", job_id)
    if status == "cancelled":
        _log.info("job_skipped_cancelled", job_id=job_id)
        return

    await db.execute(
        """
        UPDATE dm_flux.jobs
        SET status = 'processing', started_at = NOW(), worker_id = $2
        WHERE id = $1
        """,
        job_id,
        worker_id,
    )

    try:
        await pipeline.process_job(payload, worker_id)
    except pipeline.PipelineError as exc:
        await _fail_or_retry(client, payload, str(exc), retryable=exc.retryable)
    except Exception as exc:  # unexpected — treat as retryable once
        _log.error("job_unexpected_error", job_id=job_id, error=str(exc), exc_info=True)
        await _fail_or_retry(client, payload, str(exc), retryable=True)


async def _fail_or_retry(client, payload: dict, error: str, *, retryable: bool) -> None:
    from .. import db

    job_id = payload["job_id"]
    document_id = payload.get("document_id")
    retry_count = int(payload.get("retry_count", 0))
    max_retries = int(payload.get("max_retries", 3))

    if retryable and retry_count < max_retries:
        payload["retry_count"] = retry_count + 1
        await db.execute(
            """
            UPDATE dm_flux.jobs
            SET status = 'queued', retry_count = $2, error_message = $3
            WHERE id = $1
            """,
            job_id,
            retry_count + 1,
            error[:500],
        )
        if document_id:
            await db.execute(
                "UPDATE dm_core.documents SET status = 'queued', retry_count = $2 WHERE id = $1",
                document_id,
                retry_count + 1,
            )
            await audit.record_event(
                document_id=document_id, event_type="retried", detail=error[:200]
            )
        await client.rpush(QUEUE_FAILED, json.dumps(payload))
        _log.warning("job_requeued", job_id=job_id, attempt=retry_count + 1, error=error[:200])
    else:
        await db.execute(
            """
            UPDATE dm_flux.jobs
            SET status = 'failed', completed_at = NOW(), error_message = $2, error_detail = $3
            WHERE id = $1
            """,
            job_id,
            error[:500],
            error[:4000],
        )
        if document_id:
            await db.execute(
                "UPDATE dm_core.documents SET status = 'failed', error_message = $2 WHERE id = $1",
                document_id,
                error[:500],
            )
            await audit.record_event(
                document_id=document_id, event_type="failed", detail=error[:200]
            )
        # Dead-letter for operator attention.
        await client.rpush(QUEUE_DEADLETTER, json.dumps(payload))
        _log.error("job_failed", job_id=job_id, error=error[:300])


async def run() -> None:
    cfg = get_config()
    configure_logging(cfg.log_level, service="dm-flux")
    worker_id = cfg.worker_id
    _log.info("worker_starting", worker_id=worker_id, queues=WORKER_QUEUES)

    await create_pool(cfg)
    load_all()  # warm the schema cache

    # Connect to Redis with retry/backoff so the worker survives a slow queue.
    client = build_client(cfg)
    for attempt in range(1, 11):
        try:
            await client.ping()
            break
        except Exception as exc:
            _log.warning("redis_connect_retry", attempt=attempt, error=str(exc))
            await asyncio.sleep(min(2 ** attempt, 16))
    else:
        _log.error("redis_unreachable_giving_up")
        await close_pool()
        return

    _sd_notify("READY=1")
    last_ping = time.monotonic()

    while not _shutdown.is_set():
        # Watchdog ping (well within WatchdogSec=30).
        if time.monotonic() - last_ping > 20:
            _sd_notify("WATCHDOG=1")
            last_ping = time.monotonic()
        try:
            popped = await client.blpop(WORKER_QUEUES, timeout=5)
        except Exception as exc:
            _log.warning("blpop_error", error=str(exc))
            await asyncio.sleep(2)
            continue
        if popped is None:
            continue
        _queue_key, raw = popped
        await _handle_job(client, raw, worker_id)

    await client.aclose()
    await close_pool()
    _log.info("worker_stopped")


def _install_signal_handlers(loop: asyncio.AbstractEventLoop) -> None:
    def _stop(*_a):
        _log.info("worker_shutdown_signal")
        _shutdown.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _stop)
        except NotImplementedError:  # pragma: no cover
            signal.signal(sig, lambda *_: _shutdown.set())


def main() -> None:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _install_signal_handlers(loop)
    try:
        loop.run_until_complete(run())
    finally:
        loop.close()


if __name__ == "__main__":
    main()
