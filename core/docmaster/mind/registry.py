"""Model router — the single place provider selection happens.

``resolve_chat_provider`` reads the ``llm_provider`` setting and returns the
active chat/extraction provider. ``resolve_embed_provider`` ALWAYS returns the
local Ollama provider, which is the one enforcement point for the rule
"embeddings stay local (768-dim) no matter which chat provider is active".

The air-gap default is preserved on three independent levels: ``llm_provider``
defaults to ``ollama``; a cloud selection only takes effect when
``claude_allow_egress`` is true; and even then the provider itself re-checks the
gate before any request leaves the appliance.
"""

from __future__ import annotations

from typing import Any

from ..logging_setup import get_logger
from ..services import config_store
from .providers import AIProvider, ClaudeRemoteProvider, OllamaProvider

_log = get_logger("docmaster.mind.registry")

_CLOUD = {"claude_oauth", "claude_api"}


async def _cfg(key: str, default: str) -> str:
    """Read a config string, tolerating a missing/unavailable DB (returns the
    default). This keeps the air-gap default and keeps extraction working even
    if the config vault is briefly unreachable."""
    try:
        value = await config_store.get_value(key, default)
        return value if value not in (None, "") else default
    except Exception:  # pragma: no cover - defensive (DB down / no pool)
        return default


async def _cfg_bool(key: str, default: bool) -> bool:
    try:
        return await config_store.get_bool(key, default)
    except Exception:  # pragma: no cover
        return default


async def _cfg_int(key: str, default: int) -> int:
    try:
        return await config_store.get_int(key, default)
    except Exception:  # pragma: no cover
        return default


async def _local_provider() -> OllamaProvider:
    return OllamaProvider(
        model=await _cfg("llm_primary_model", "llama3.1:8b-q4_K_M"),
        embed_model=await _cfg("llm_embedding_model", "nomic-embed-text"),
        vision_model=await _cfg("llm_vision_model", "qwen2.5-vl:7b"),
    )


async def _cloud_provider(selector: str) -> AIProvider | None:
    """Build a cloud provider only when fully configured and egress-allowed."""
    if not await _cfg_bool("claude_allow_egress", False):
        _log.info("cloud_provider_gated", selector=selector, reason="egress_disabled")
        return None
    token = await _cfg("claude_oauth_token", "")
    if selector == "claude_api":
        # Back-compat: the API-key provider reads the legacy claude_api_key.
        token = await _cfg("claude_api_key", "") or token
    if not token:
        _log.warning("cloud_provider_misconfigured", selector=selector, reason="no_token")
        return None
    return ClaudeRemoteProvider(
        auth_mode="oauth" if selector == "claude_oauth" else "api_key",
        token=token,
        model=await _cfg("claude_cloud_model", "claude-opus-5-5"),
        base_url=await _cfg("claude_oauth_base_url", "https://api.anthropic.com"),
        beta_header=await _cfg("claude_oauth_beta_header", "oauth-2025-04-20"),
        max_tokens=await _cfg_int("claude_max_tokens", 4096),
        allow_egress=True,
    )


async def resolve_chat_provider() -> AIProvider:
    """Return the active chat/extraction provider (falls back to local)."""
    selector = (await _cfg("llm_provider", "ollama")).strip().lower()
    if selector in _CLOUD:
        provider = await _cloud_provider(selector)
        if provider is not None:
            return provider
        # Misconfigured or gated → degrade to local rather than fail.
    return await _local_provider()


async def resolve_embed_provider() -> OllamaProvider:
    """Embeddings are ALWAYS local — never a cloud provider (768-dim contract)."""
    return await _local_provider()


async def provider_status() -> dict[str, Any]:
    """Health summary for /dm/mind/status and the Sentinel health page."""
    selector = (await _cfg("llm_provider", "ollama")).strip().lower()
    provider = await resolve_chat_provider()
    status = await provider.status()
    status["configured_provider"] = selector
    status["active_provider"] = provider.name
    # Always report local embedding availability too (embeddings never go cloud).
    local = await _local_provider()
    status["embed_available"] = await local.is_available()
    status["embed_model"] = await _cfg("llm_embedding_model", "nomic-embed-text")
    return status
