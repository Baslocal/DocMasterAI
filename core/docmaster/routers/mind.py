"""/dm/mind — LLM runtime status, models, direct inference."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from ..deps import CurrentOperator, get_current_operator, require_role
from ..mind import ollama_client
from ..models import InferRequest
from ..services import config_store

router = APIRouter(prefix="/dm/mind", tags=["mind"])


@router.get("/status")
async def status(operator: CurrentOperator = Depends(get_current_operator)):
    result = await ollama_client.status()
    result["primary_model"] = await config_store.get_value(
        "llm_primary_model", "llama3.1:8b-q4_K_M"
    )
    return result


@router.get("/models")
async def models(operator: CurrentOperator = Depends(get_current_operator)):
    return {"models": await ollama_client.list_models()}


@router.post("/infer")
async def infer(
    body: InferRequest, operator: CurrentOperator = Depends(require_role("operator"))
):
    model = body.model or await config_store.get_value(
        "llm_primary_model", "llama3.1:8b-q4_K_M"
    )
    return await ollama_client.infer(
        prompt=body.prompt,
        model=model,
        temperature=body.temperature,
        format_json=body.format_json,
    )
