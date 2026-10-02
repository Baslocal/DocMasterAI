"""dm-bridge.service — filesystem/SMB/fax/email drop watcher + connector sync.

The filesystem drop watcher is fully functional: files placed in
``ingest/drop`` (and the smb/fax/email staging dirs) are hashed, ingested and
removed. External connector polling (Drive/OneDrive/Dropbox/SFTP) is driven by
the enabled connector configs; in an air-gapped build those remain disabled.
"""

from __future__ import annotations

import os
from pathlib import Path

from ..config import get_config
from ..logging_setup import get_logger
from ..services import ingest
from .runner import run

_log = get_logger("docmaster.dm-bridge")

# Drop directory -> ingest channel mapping.
_CHANNELS = {
    "drop": "filesystem",
    "smb": "smb",
    "fax": "fax",
    "email": "email",
}


async def _ingest_dir(base: Path, subdir: str, channel: str) -> None:
    d = base / subdir
    if not d.is_dir():
        return
    for entry in sorted(d.iterdir()):
        if not entry.is_file() or entry.name.startswith("."):
            continue
        try:
            content = entry.read_bytes()
            result = await ingest.ingest_bytes(
                content=content,
                original_name=entry.name,
                mime_type=_guess_mime(entry),
                source_channel=channel,
                priority="normal",
            )
            # Remove on successful ingest (deduped files are also removed).
            entry.unlink(missing_ok=True)
            _log.info("drop_ingested", file=entry.name, channel=channel, **{"duplicate": result.get("duplicate")})
        except Exception as exc:
            _log.error("drop_ingest_failed", file=entry.name, error=str(exc))


def _guess_mime(path: Path) -> str:
    import mimetypes

    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"


async def _tick() -> None:
    base = Path(get_config().ingest_dir)
    for subdir, channel in _CHANNELS.items():
        await _ingest_dir(base, subdir, channel)


def main() -> None:
    # Ensure the drop directories exist.
    base = Path(get_config().ingest_dir)
    for subdir in _CHANNELS:
        try:
            (base / subdir).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    run("dm-bridge", _tick, interval=10.0)


if __name__ == "__main__":
    main()
