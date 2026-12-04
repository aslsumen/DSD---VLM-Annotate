"""Prompt refinement endpoint ("Improve prompt") backed by the Gemini API."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from ..config import Settings
from ..deps import Principal, get_current_principal, settings_dep
from ..errors import ApiError
from ..schemas import PromptRefineOut, PromptRefineRequest
from ..services.prompt_refinement import PromptRefineError, refine_prompt

router = APIRouter(tags=["prompts"])


@router.post("/prompts/refine", response_model=PromptRefineOut)
def refine_search_prompt(
    payload: PromptRefineRequest,
    settings: Settings = Depends(settings_dep),
    _principal: Principal = Depends(get_current_principal),
) -> PromptRefineOut:
    """Turn a vague prompt into a visual, atomic query for temporal grounding.

    Configuration is optional by design: without ``GEMINI_API_KEY`` the endpoint
    answers 503 with a descriptive code so the UI can keep working with plain
    prompts.  Gemini quota and timeout errors are mapped to stable API codes.
    """
    try:
        result = refine_prompt(payload.prompt, payload.instructions, settings)
    except PromptRefineError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message, exc.details) from exc
    return PromptRefineOut(
        refined_prompt=result.refined_prompt,
        improvements=result.improvements,
        suggestions=result.suggestions,
        model=result.model,
    )
