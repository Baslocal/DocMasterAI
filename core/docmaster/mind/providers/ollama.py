"""Local Ollama provider — the default, air-gapped path.

A thin adapter over :mod:`docmaster.mind.ollama_client` that preserves its exact
behaviour (localhost-only transport, 768-dim embedding validation, graceful
``is_available`` degradation). This is the only provider the embed resolver ever
returns, so the ``vector(768)`` contract is always honoured.
"""

from __future__ import annotations

from typing import Any, Optional

from .. import ollama_client
from .base import AIProvider


class OllamaProvider(AIProvider):
    name = "ollama"

    def __init__(
        self,
        *,
        model: str = "llama3.1:8b-q4_K_M",
        embed_model: str = "nomic-embed-text",
        vision_model: str = "qwen2.5-vl:7b",
    ) -> None:
        self._model = model or "llama3.1:8b-q4_K_M"
        self._embed_model = embed_model or "nomic-embed-text"
        self._vision_model = vision_model or "qwen2.5-vl:7b"

    @property
    def engine_tag(self) -> str:
        # Preserve the historical audit value: the model name itself.
        return self._model

    @property
    def model(self) -> str:
        return self._model

    async def is_available(self) -> bool:
        return await ollama_client.is_available()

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
        return await ollama_client.chat_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model or self._model,
            num_ctx=num_ctx,
            temperature=temperature,
            timeout=timeout,
        )

    async def infer(
        self,
        *,
        prompt: str,
        model: Optional[str] = None,
        temperature: float = 0.0,
        format_json: bool = False,
    ) -> dict[str, Any]:
        return await ollama_client.infer(
            prompt=prompt,
            model=model or self._model,
            temperature=temperature,
            format_json=format_json,
        )

    async def embed(self, text: str, model: Optional[str] = None) -> list[float]:
        return await ollama_client.embed(text, model=model or self._embed_model)

    async def generate_vision(
        self, *, model: Optional[str] = None, prompt: str, image_b64: str, timeout: float = 180.0
    ) -> str:
        return await ollama_client.generate_vision(
            model=model or self._vision_model,
            prompt=prompt,
            image_b64=image_b64,
            timeout=timeout,
        )

    async def status(self) -> dict[str, Any]:
        result = await ollama_client.status()
        result.setdefault("provider", self.name)
        result["primary_model"] = self._model
        result["is_cloud"] = False
        return result

    async def list_models(self) -> list[dict[str, Any]]:
        if not await ollama_client.is_available():
            return []
        return await ollama_client.list_models()
