"""dm-mind — local LLM runtime (Ollama) wrapper and model router.

The model router (:mod:`docmaster.mind.registry`) selects the active provider
from the ``llm_provider`` setting: local Ollama by default, or an opt-in,
egress-gated Anthropic cloud provider (Claude CLI OAuth bearer token / API key).
"""

from .registry import (
    provider_status,
    resolve_chat_provider,
    resolve_embed_provider,
)

__all__ = ["provider_status", "resolve_chat_provider", "resolve_embed_provider"]
