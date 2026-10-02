"""Async Ollama client used by the extraction and embedding stages.

All inference calls pin ``format='json'`` and ``temperature=0.0`` for the
extraction path (STRICT RULES: deterministic, JSON-mode — pitfalls 9 & 10).
Ollama is a localhost-only service (127.0.0.1:11434). Every method degrades
gracefully: :func:`is_available` lets callers fall back to the deterministic
offline extractor when the runtime is not reachable (air-gapped bring-up,
CPU-constrained pilots, or this container where no model is pulled).
"""

from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from ..config import get_config
from ..errors import DMError
from ..logging_setup import get_logger

_log = get_logger("docmaster.mind")

EMBED_DIM = 768  # nomic-embed-text


def _base_url() -> str:
    return get_config().ollama_base_url


async def is_available(timeout: float = 2.0) -> bool:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(f"{_base_url()}/api/tags")
            return resp.status_code == 200
    except (httpx.HTTPError, OSError):
        return False


async def list_models() -> list[dict[str, Any]]:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{_base_url()}/api/tags")
            resp.raise_for_status()
            return resp.json().get("models", [])
    except (httpx.HTTPError, OSError) as exc:
        raise DMError("DM_5004", detail=f"list_models failed: {exc}")


async def status() -> dict[str, Any]:
    """Loaded-model / latency summary for /dm/mind/status and the health page."""
    available = await is_available()
    if not available:
        return {"available": False, "models": [], "latency_ms": None}
    t0 = time.perf_counter()
    models = await list_models()
    latency = int((time.perf_counter() - t0) * 1000)
    cfg = get_config()
    return {
        "available": True,
        "primary_model": None,  # filled by the router from config
        "models": [m.get("name") for m in models],
        "latency_ms": latency,
        "host": cfg.ollama_host,
    }


async def chat_json(
    *,
    system_prompt: str,
    user_prompt: str,
    model: str,
    num_ctx: int = 8192,
    temperature: float = 0.0,
    timeout: float = 120.0,
) -> str:
    """Call /api/chat with JSON mode. Returns the raw message content string."""
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "format": "json",  # mandatory — pitfall 10
        "stream": False,
        "options": {"temperature": temperature, "num_ctx": num_ctx},
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{_base_url()}/api/chat", json=payload)
            resp.raise_for_status()
            return resp.json()["message"]["content"]
    except (httpx.HTTPError, OSError, KeyError) as exc:
        raise DMError("DM_5004", detail=f"chat_json failed: {exc}")


async def generate_vision(
    *, model: str, prompt: str, image_b64: str, timeout: float = 180.0
) -> str:
    """olmOCR last-resort path via a vision model (qwen2.5-vl:7b)."""
    payload = {"model": model, "prompt": prompt, "images": [image_b64], "stream": False}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{_base_url()}/api/generate", json=payload)
            resp.raise_for_status()
            return resp.json().get("response", "")
    except (httpx.HTTPError, OSError) as exc:
        raise DMError("DM_5004", detail=f"generate_vision failed: {exc}")


async def embed(text: str, model: str = "nomic-embed-text", timeout: float = 30.0) -> list[float]:
    """Return a 768-dim embedding. Raises DM_5004 if the runtime is down."""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{_base_url()}/api/embeddings",
                json={"model": model, "prompt": text},
            )
            resp.raise_for_status()
            vec = resp.json().get("embedding", [])
            if len(vec) != EMBED_DIM:
                raise DMError(
                    "DM_5004",
                    detail=f"embedding dim {len(vec)} != {EMBED_DIM}",
                )
            return vec
    except (httpx.HTTPError, OSError) as exc:
        raise DMError("DM_5004", detail=f"embed failed: {exc}")


async def infer(
    *, prompt: str, model: Optional[str] = None, temperature: float = 0.0, format_json: bool = False
) -> dict[str, Any]:
    """Direct generate call for /dm/mind/infer."""
    cfg = get_config()
    payload: dict[str, Any] = {
        "model": model or "llama3.1:8b-q4_K_M",
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": temperature},
    }
    if format_json:
        payload["format"] = "json"
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{_base_url()}/api/generate", json=payload)
            resp.raise_for_status()
            data = resp.json()
            return {
                "model": payload["model"],
                "response": data.get("response", ""),
                "total_duration_ms": int(data.get("total_duration", 0) / 1_000_000),
            }
    except (httpx.HTTPError, OSError) as exc:
        raise DMError("DM_5004", detail=f"infer failed: {exc}")
