"""Shared daemon scaffolding: startup, graceful shutdown, systemd watchdog."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import time
from typing import Awaitable, Callable

from ..config import get_config
from ..db import close_pool, create_pool
from ..logging_setup import configure_logging, get_logger


def sd_notify(state: str) -> None:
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


async def run_loop(
    *,
    service: str,
    tick: Callable[[], Awaitable[None]],
    interval: float,
    needs_db: bool = True,
) -> None:
    cfg = get_config()
    configure_logging(cfg.log_level, service=service)
    log = get_logger(f"docmaster.{service}")
    log.info("daemon_starting", interval=interval)

    if needs_db:
        await create_pool(cfg)

    shutdown = asyncio.Event()

    def _stop(*_a):
        log.info("daemon_shutdown_signal")
        shutdown.set()

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _stop)
        except NotImplementedError:  # pragma: no cover
            pass

    sd_notify("READY=1")
    last_ping = time.monotonic()
    while not shutdown.is_set():
        try:
            await tick()
        except Exception as exc:  # a daemon tick must never crash the loop
            log.error("daemon_tick_error", error=str(exc), exc_info=True)
        if time.monotonic() - last_ping > 20:
            sd_notify("WATCHDOG=1")
            last_ping = time.monotonic()
        try:
            await asyncio.wait_for(shutdown.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass

    if needs_db:
        await close_pool()
    log.info("daemon_stopped")


def run(service: str, tick, interval: float, needs_db: bool = True) -> None:
    asyncio.run(run_loop(service=service, tick=tick, interval=interval, needs_db=needs_db))
