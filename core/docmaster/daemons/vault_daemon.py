"""dm-vault.service — license validation and vault key warm-keep.

On each tick: derives/validates the hardware-bound vault key (self-test) and
re-evaluates license state (expiry, fingerprint drift), logging degraded
conditions. The master key lives in memory only — never written or logged.
"""

from __future__ import annotations

from ..logging_setup import get_logger
from ..services import license_service
from ..vault_crypto import self_test
from .runner import run

_log = get_logger("docmaster.dm-vault")


async def _tick() -> None:
    ok = self_test()
    if not ok:
        _log.error("vault_self_test_failed")
    try:
        state = await license_service.get_state()
        if state.get("status") in {"expired", "fingerprint_warning"}:
            _log.warning("license_attention", status=state.get("status"))
        elif state.get("status") == "expiring_soon":
            _log.info("license_expiring_soon", days=state.get("days_remaining"))
    except Exception as exc:
        _log.warning("license_check_failed", error=str(exc))


def main() -> None:
    run("dm-vault", _tick, interval=3600.0)


if __name__ == "__main__":
    main()
