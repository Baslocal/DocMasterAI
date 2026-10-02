"""Load document-type extraction schemas from disk and cache them.

Schemas live in ``core/schemas/`` (configurable via DM_SCHEMAS_DIR). Adding a
document type is a schema file + worker restart — no DB migration (Phase 3).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from ..config import get_config
from ..logging_setup import get_logger

_log = get_logger("docmaster.worker.schemas")

_FALLBACK_UNKNOWN = {
    "doc_type": "unknown",
    "display_name": "Unclassified Document",
    "full_text_only": True,
    "fields": [
        {
            "name": "content",
            "display_name": "Full Text",
            "type": "text",
            "required": True,
            "description": "Complete extracted text of the document",
        }
    ],
}


@lru_cache(maxsize=1)
def load_all() -> dict[str, dict]:
    schemas_dir = Path(get_config().schemas_dir)
    schemas: dict[str, dict] = {}
    if schemas_dir.is_dir():
        for path in sorted(schemas_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text())
                schemas[data["doc_type"]] = data
            except (OSError, json.JSONDecodeError, KeyError) as exc:
                _log.warning("schema_load_failed", path=str(path), error=str(exc))
    if "unknown" not in schemas:
        schemas["unknown"] = _FALLBACK_UNKNOWN
    _log.info("schemas_loaded", types=sorted(schemas.keys()), dir=str(schemas_dir))
    return schemas


def get_schema(doc_type: str) -> dict:
    schemas = load_all()
    return schemas.get(doc_type) or schemas["unknown"]
