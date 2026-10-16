"""Provider-layer unit tests — no network, no DB.

Covers the Claude CLI OAuth bearer provider's auth/header contract, the air-gap
egress gate, the identity-block system shaping, and that embeddings are never a
cloud capability.
"""

from __future__ import annotations

import pytest

from docmaster.errors import DMError
from docmaster.mind.providers import ClaudeRemoteProvider, OllamaProvider


def test_ollama_provider_tags():
    p = OllamaProvider(model="llama3.1:8b-q4_K_M")
    assert p.engine_tag == "llama3.1:8b-q4_K_M"  # preserves the audit-trail value
    assert p.model == "llama3.1:8b-q4_K_M"
    assert p.is_cloud is False


def test_claude_oauth_headers_use_bearer_and_beta():
    p = ClaudeRemoteProvider(
        auth_mode="oauth", token="sk-ant-oat01-abc", model="claude-opus-5-5", allow_egress=True
    )
    h = p._headers()
    assert h["Authorization"] == "Bearer sk-ant-oat01-abc"
    assert h["anthropic-beta"] == "oauth-2025-04-20"
    assert h["anthropic-version"] == "2023-06-01"
    assert "x-api-key" not in h
    assert p.name == "claude_oauth" and p.engine_tag == "claude_oauth" and p.is_cloud is True


def test_claude_oauth_system_identity_block_first():
    p = ClaudeRemoteProvider(auth_mode="oauth", token="t", model="m", allow_egress=True)
    blocks = p._system_blocks("EXTRACT INVOICE FIELDS")
    assert isinstance(blocks, list) and len(blocks) == 2
    assert blocks[0]["text"].startswith("You are Claude Code")
    assert blocks[1]["text"] == "EXTRACT INVOICE FIELDS"


def test_claude_apikey_headers_and_plain_system():
    p = ClaudeRemoteProvider(
        auth_mode="api_key", token="sk-ant-api03-xyz", model="claude-opus-5-5", allow_egress=True
    )
    h = p._headers()
    assert h["x-api-key"] == "sk-ant-api03-xyz"
    assert "Authorization" not in h and "anthropic-beta" not in h
    assert p._system_blocks("S") == "S"  # api-key mode uses a plain system string
    assert p.name == "claude_api"


async def test_claude_egress_gate_is_available():
    # Egress disabled → unavailable even with a token (air-gap default).
    off = ClaudeRemoteProvider(auth_mode="oauth", token="t", model="m", allow_egress=False)
    assert await off.is_available() is False
    # Egress allowed but no credential → unavailable.
    no_token = ClaudeRemoteProvider(auth_mode="oauth", token="", model="m", allow_egress=True)
    assert await no_token.is_available() is False
    # Both set → available (no network probe performed).
    on = ClaudeRemoteProvider(auth_mode="oauth", token="t", model="m", allow_egress=True)
    assert await on.is_available() is True


async def test_cloud_providers_never_embed():
    p = ClaudeRemoteProvider(auth_mode="oauth", token="t", model="m", allow_egress=True)
    with pytest.raises(NotImplementedError):
        await p.embed("anything")


async def test_cloud_request_blocked_when_egress_off():
    p = ClaudeRemoteProvider(auth_mode="oauth", token="t", model="m", allow_egress=False)
    with pytest.raises(DMError):
        await p.chat_json(system_prompt="s", user_prompt="u")
