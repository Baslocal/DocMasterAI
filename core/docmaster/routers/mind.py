"""/dm/mind — LLM runtime status, models, direct inference, AI-assisted edit.

Every endpoint routes through the model router, so the same surface serves the
local Ollama default and the opt-in Anthropic cloud providers transparently —
the UI never needs to know which provider is active.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from ..deps import CurrentOperator, get_current_operator, require_role
from ..mind import provider_status, resolve_chat_provider
from ..models import InferRequest, TransformRequest

router = APIRouter(prefix="/dm/mind", tags=["mind"])


@router.get("/status")
async def status(operator: CurrentOperator = Depends(get_current_operator)):
    return await provider_status()


@router.get("/models")
async def models(operator: CurrentOperator = Depends(get_current_operator)):
    provider = await resolve_chat_provider()
    return {"provider": provider.name, "models": await provider.list_models()}


@router.post("/infer")
async def infer(
    body: InferRequest, operator: CurrentOperator = Depends(require_role("operator"))
):
    provider = await resolve_chat_provider()
    return await provider.infer(
        prompt=body.prompt,
        model=body.model or provider.model,
        temperature=body.temperature,
        format_json=body.format_json,
    )


@router.post("/transform")
async def transform(
    body: TransformRequest, operator: CurrentOperator = Depends(require_role("operator"))
):
    """AI-assisted edit — apply an instruction to a block of text (summarize,
    reformat, fix grammar, extract action items, …) via the active provider."""
    provider = await resolve_chat_provider()
    prompt = (
        f"{body.instruction.strip()}\n\n"
        "Apply the instruction to the text below. Return ONLY the transformed "
        "text with no preamble, commentary or code fences.\n\n---\n"
        f"{body.text}"
    )
    result = await provider.infer(prompt=prompt, model=provider.model, temperature=body.temperature)
    return {
        "provider": provider.name,
        "model": result.get("model"),
        "result": (result.get("response") or "").strip(),
    }
