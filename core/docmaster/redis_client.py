"""Redis queue client and queue-name constants (Phase 2 Track 2).

Four lists form the queue. Workers BLPOP across high→normal→low in priority
order. ``failed`` and ``deadletter`` are drained by the retry cron, not by
workers. All connections authenticate with ``DM_REDIS_PASSWORD``.
"""

from __future__ import annotations

from typing import Optional

import redis.asyncio as aioredis

from .config import Config, get_config
from .errors import DMError
from .logging_setup import get_logger

_log = get_logger("docmaster.redis")

# Queue keys (exact — referenced by the worker and the /dm/flux API).
QUEUE_HIGH = "dm:queue:high"
QUEUE_NORMAL = "dm:queue:normal"
QUEUE_LOW = "dm:queue:low"
QUEUE_FAILED = "dm:queue:failed"
QUEUE_DEADLETTER = "dm:queue:deadletter"

# Priority-ordered list the worker blocks on.
WORKER_QUEUES = [QUEUE_HIGH, QUEUE_NORMAL, QUEUE_LOW]

PRIORITY_TO_QUEUE = {
    "high": QUEUE_HIGH,
    "normal": QUEUE_NORMAL,
    "low": QUEUE_LOW,
}

_client: Optional[aioredis.Redis] = None


def build_client(cfg: Config | None = None) -> aioredis.Redis:
    cfg = cfg or get_config()
    return aioredis.Redis(
        host=cfg.redis_host,
        port=cfg.redis_port,
        password=cfg.redis_password or None,
        decode_responses=True,
        socket_connect_timeout=5,
        health_check_interval=30,
    )


async def get_client() -> aioredis.Redis:
    global _client
    if _client is None:
        _client = build_client()
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def ping() -> bool:
    try:
        client = await get_client()
        return bool(await client.ping())
    except (OSError, aioredis.RedisError) as exc:
        raise DMError("DM_5003", detail=f"redis ping failed: {exc}")


async def queue_depths() -> dict[str, int]:
    """Return the current length of every queue for the dashboard/health view."""
    client = await get_client()
    keys = [QUEUE_HIGH, QUEUE_NORMAL, QUEUE_LOW, QUEUE_FAILED, QUEUE_DEADLETTER]
    try:
        pipe = client.pipeline()
        for key in keys:
            pipe.llen(key)
        values = await pipe.execute()
    except (OSError, aioredis.RedisError) as exc:
        raise DMError("DM_5003", detail=f"queue_depths failed: {exc}")
    return {key.split(":")[-1]: int(v or 0) for key, v in zip(keys, values)}


async def total_pending() -> int:
    depths = await queue_depths()
    return depths.get("high", 0) + depths.get("normal", 0) + depths.get("low", 0)


async def push_job(priority: str, payload_json: str) -> None:
    """RPUSH a serialized job onto the queue matching its priority."""
    queue = PRIORITY_TO_QUEUE.get(priority, QUEUE_NORMAL)
    client = await get_client()
    try:
        await client.rpush(queue, payload_json)
    except (OSError, aioredis.RedisError) as exc:
        raise DMError("DM_5003", detail=f"push_job failed: {exc}")
