"""Anthropic cloud provider — Claude CLI OAuth bearer token (and API key).

Opt-in, air-gap-breaking provider. It only ever activates when the operator has
explicitly set ``claude_allow_egress = true`` AND configured a credential; the
registry enforces that gate, and :meth:`is_available` double-checks it so a mere
status probe never leaks traffic off the appliance.

Two auth modes over the same ``POST /v1/messages`` contract:

* ``oauth``  — ``Authorization: Bearer <token>`` plus the ``anthropic-beta``
  OAuth header, no ``x-api-key``. The token is the one minted by
  ``claude setup-token`` in the Claude CLI. Because that credential is scoped
  to Claude Code, the request's FIRST system block must identify as Claude
  Code; the real instructions follow as a second system block so extraction
  behaviour is unchanged.
* ``api_key`` — the classic ``x-api-key`` header (back-compat with the previous
  hybrid path and the ``claude_api_key`` setting).

Embeddings are intentionally NOT implemented (Anthropic has no embeddings
endpoint); the registry keeps embeddings on the local 768-dim model regardless.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from ...errors import DMError
from ...logging_setup import get_logger
from .base import AIProvider

_log = get_logger("docmaster.mind.claude")

# Required identity for Claude-CLI-scoped OAuth credentials. Sent as the first
# system block so the actual task prompt (second block) is still obeyed.
_CLAUDE_CODE_IDENTITY = "You are Claude Code, Anthropic's official CLI for Claude."
_ANTHROPIC_VERSION = "2023-06-01"


class ClaudeRemoteProvider(AIProvider):
    """Anthropic Messages API provider in OAuth-bearer or API-key mode."""

    def __init__(
        self,
        *,
        auth_mode: str,
        token: str,
        model: str,
        base_url: str = "https://api.anthropic.com",
        beta_header: str = "oauth-2025-04-20",
        max_tokens: int = 4096,
        allow_egress: bool = False,
    ) -> None:
        self._auth_mode = "oauth" if auth_mode == "oauth" else "api_key"
        self._token = (token or "").strip()
        self._model = model or "claude-opus-5-5"
        self._base_url = (base_url or "https://api.anthropic.com").rstrip("/")
        self._beta_header = beta_header or "oauth-2025-04-20"
        self._max_tokens = max_tokens if max_tokens and max_tokens > 0 else 4096
        self._allow_egress = bool(allow_egress)

    @property
    def name(self) -> str:  # type: ignore[override]
        return "claude_oauth" if self._auth_mode == "oauth" else "claude_api"

    @property
    def engine_tag(self) -> str:
        return self.name

    @property
    def model(self) -> str:
        return self._model

    @property
    def is_cloud(self) -> bool:
        return True

    async def is_available(self) -> bool:
        # No network probe: availability is "configured + egress allowed". This
        # keeps the air-gap intact (a status call must not reach the internet)
        # and never raises.
        return bool(self._allow_egress and self._token)

    # --- transport --------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers = {
            "anthropic-version": _ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        if self._auth_mode == "oauth":
            headers["Authorization"] = f"Bearer {self._token}"
            headers["anthropic-beta"] = self._beta_header
        else:
            headers["x-api-key"] = self._token
        return headers

    def _system_blocks(self, system_prompt: str) -> Any:
        if self._auth_mode == "oauth":
            # Claude-Code-scoped credential: identity block first, task second.
            return [
                {"type": "text", "text": _CLAUDE_CODE_IDENTITY},
                {"type": "text", "text": system_prompt},
            ]
        return system_prompt

    async def _post_messages(self, body: dict[str, Any], timeout: float) -> str:
        if not self._allow_egress:
            raise DMError("DM_5004", detail="cloud egress disabled (claude_allow_egress=false)")
        if not self._token:
            raise DMError("DM_5004", detail="cloud provider has no credential configured")
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/v1/messages", headers=self._headers(), json=body
                )
                resp.raise_for_status()
                data = resp.json()
                parts = [
                    block.get("text", "")
                    for block in data.get("content", [])
                    if block.get("type") == "text"
                ]
                return "".join(parts)
        except httpx.HTTPStatusError as exc:
            # Never surface the credential or a stack trace; log the status only.
            _log.warning("claude_http_error", provider=self.name, status=exc.response.status_code)
            raise DMError("DM_5004", detail=f"anthropic {exc.response.status_code}")
        except (httpx.HTTPError, OSError, KeyError, ValueError) as exc:
            _log.warning("claude_request_failed", provider=self.name, error=str(exc))
            raise DMError("DM_5004", detail=f"anthropic request failed: {exc}")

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
        body = {
            "model": model or self._model,
            "max_tokens": self._max_tokens,
            "system": self._system_blocks(
                system_prompt
                + "\n\nReturn ONLY a single valid JSON object — no prose, no markdown fences."
            ),
            "messages": [{"role": "user", "content": user_prompt}],
        }
        return await self._post_messages(body, timeout)

    async def infer(
        self,
        *,
        prompt: str,
        model: Optional[str] = None,
        temperature: float = 0.0,
        format_json: bool = False,
    ) -> dict[str, Any]:
        system = "You are a helpful document assistant."
        if format_json:
            system += " Return ONLY valid JSON."
        body = {
            "model": model or self._model,
            "max_tokens": self._max_tokens,
            "system": self._system_blocks(system),
            "messages": [{"role": "user", "content": prompt}],
        }
        text = await self._post_messages(body, timeout=120.0)
        return {"model": model or self._model, "response": text, "total_duration_ms": None}

    async def generate_vision(
        self, *, model: Optional[str] = None, prompt: str, image_b64: str, timeout: float = 180.0
    ) -> str:
        body = {
            "model": model or self._model,
            "max_tokens": self._max_tokens,
            "system": self._system_blocks("You are a precise OCR and document vision assistant."),
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/png",
                                "data": image_b64,
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        return await self._post_messages(body, timeout)

    async def status(self) -> dict[str, Any]:
        available = await self.is_available()
        return {
            "available": available,
            "provider": self.name,
            "primary_model": self._model,
            "is_cloud": True,
            "host": self._base_url,
            "egress_allowed": self._allow_egress,
            "credential_configured": bool(self._token),
        }
