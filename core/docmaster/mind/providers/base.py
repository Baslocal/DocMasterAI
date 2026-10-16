"""Pluggable LLM provider interface.

Every provider exposes the exact call surface the extraction / embedding /
inference code already expected from ``ollama_client``, so swapping providers
requires no change at the call sites. Two invariants the whole layer upholds:

* ``is_available()`` NEVER raises — callers use it to decide local vs. offline
  degradation. Every other method MAY raise :class:`DMError` and the caller
  degrades gracefully.
* Embeddings are a local-only concern (the ``vector(768)`` DB contract is
  pinned to ``nomic-embed-text``). Cloud providers deliberately leave
  :meth:`embed` unimplemented so the registry's embed resolver can never hand
  back a cloud embedder.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional


class AIProvider(ABC):
    """Common async surface shared by local and cloud model providers."""

    #: Short stable identifier ("ollama", "claude_oauth", "claude_api").
    name: str = "base"

    @property
    def engine_tag(self) -> str:
        """Value written to ``dm_core.extractions.ocr_engine`` (audit trail)."""
        return self.name

    @property
    def model(self) -> str:
        """Default chat/extraction model id for this provider."""
        return ""

    @property
    def is_cloud(self) -> bool:
        return False

    @abstractmethod
    async def is_available(self) -> bool:
        """Cheap reachability/readiness probe. Must never raise."""

    @abstractmethod
    async def chat_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model: Optional[str] = None,
        num_ctx: int = 8192,
        temperature: float = 0.0,
        timeout: float = 120.0,
    ) -> str:
        """Return the raw JSON-mode completion string."""

    async def infer(
        self,
        *,
        prompt: str,
        model: Optional[str] = None,
        temperature: float = 0.0,
        format_json: bool = False,
    ) -> dict[str, Any]:
        raise NotImplementedError

    async def embed(self, text: str, model: Optional[str] = None) -> list[float]:
        # Cloud providers never embed — forces the local-embed fallback.
        raise NotImplementedError("embeddings are a local-only capability")

    async def generate_vision(
        self, *, model: Optional[str] = None, prompt: str, image_b64: str, timeout: float = 180.0
    ) -> str:
        raise NotImplementedError

    async def status(self) -> dict[str, Any]:
        available = await self.is_available()
        return {
            "available": available,
            "provider": self.name,
            "primary_model": self.model,
            "is_cloud": self.is_cloud,
        }

    async def list_models(self) -> list[dict[str, Any]]:
        return [{"name": self.model}] if self.model else []
