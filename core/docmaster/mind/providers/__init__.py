"""Pluggable LLM providers (local Ollama default; opt-in Anthropic cloud)."""

from .base import AIProvider
from .claude_remote import ClaudeRemoteProvider
from .ollama import OllamaProvider

__all__ = ["AIProvider", "ClaudeRemoteProvider", "OllamaProvider"]
