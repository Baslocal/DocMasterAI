"""dm-sentinel.service — periodic health snapshots (every 30 min by default)."""

from __future__ import annotations

from ..services import sentinel
from .runner import run


async def _tick() -> None:
    await sentinel.health(persist=True)


def main() -> None:
    run("dm-sentinel", _tick, interval=1800.0)


if __name__ == "__main__":
    main()
