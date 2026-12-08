"""Prompt refinement through the Gemini API.

The endpoint is deliberately small and optional: if no ``GEMINI_API_KEY`` is
configured, the API returns a descriptive 503 instead of breaking the app.
The heavy SDK import is lazy so the backend can start without ``google-genai``
installed (the endpoint then reports that dependency as unavailable).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

SYSTEM_PROMPT = """\
You are a prompt engineer for zero-shot temporal action localization / video grounding.
Your job is to turn a vague event description into a precise, visual, atomic query that a
video-language model (VideoJev-4B or Gemini) can localize as [start_time, end_time].

The single most important rule is semantic fidelity: the refined prompt must describe
exactly the same event as the original user prompt, no more and no less.

Rules:
1. Never add a person, object, body part, tool, mechanism, location, direction, motion
   detail, completion state, emotion, intention, consequence or extra qualification that
   is absent from the original prompt. This applies in every language and even when the
   user asks for "more detail" or "without inventing details".
2. You MAY translate the prompt, remove filler/abstract wording, resolve grammar and make
   the original wording clearer and more visual. You may not turn an unspecified detail
   into a specified one. Example: do not turn "opens a door" into "grips the handle and
   pulls the door fully open".
3. Put every optional enrichment or assumption in the `suggestions` array only, phrased as
   a proposal for the human to accept or reject. Never put optional details in
   `refined_prompt`.
4. If the input contains several actions, keep the main one in `refined_prompt` and list
   the others in `suggestions`; do not merge them into a new compound event.
5. Prefer 1-3 short sentences and stay under 400 characters.
6. Keep the language of the user's prompt unless the extra instructions explicitly ask for
   translation. Preserve the original event's level of specificity.
7. Return strict JSON only, no markdown: {"refined_prompt": str,
   "improvements": [str], "suggestions": [str]}. improvements are short reasons why the
   rewrite helps detection; suggestions are optional follow-ups for the human.
"""

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class PromptRefineError(Exception):
    """A refinement failure with an HTTP status and a stable API error code."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


@dataclass(frozen=True)
class RefinedPrompt:
    refined_prompt: str
    improvements: list[str]
    suggestions: list[str]
    model: str | None = None


def build_user_prompt(prompt: str, instructions: str | None) -> str:
    extra = instructions.strip() if instructions else ""
    fidelity = (
        "Strict fidelity reminder: refined_prompt must contain no detail that is not in the "
        "original prompt. Put optional additions only in suggestions."
    )
    if extra:
        return (
            f"Original prompt:\n{prompt.strip()}\n\nExtra instructions from the user:\n{extra}"
            f"\n\n{fidelity}"
        )
    return f"Original prompt:\n{prompt.strip()}\n\n{fidelity}"


def parse_refinement(text: str, *, model: str | None = None) -> RefinedPrompt:
    """Parse the model's JSON, tolerating fenced blocks and surrounding prose."""
    cleaned = _FENCE.sub("", text.strip()).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise PromptRefineError(
            502,
            "GEMINI_INVALID_RESPONSE",
            "Gemini returned a response without a JSON object.",
        )
    try:
        payload = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise PromptRefineError(
            502,
            "GEMINI_INVALID_RESPONSE",
            "Gemini returned invalid JSON.",
            {"error": str(exc)},
        ) from exc
    if not isinstance(payload, dict):
        raise PromptRefineError(502, "GEMINI_INVALID_RESPONSE", "Gemini returned a non-object JSON value.")

    refined = payload.get("refined_prompt")
    if not isinstance(refined, str) or not refined.strip():
        raise PromptRefineError(
            502,
            "GEMINI_INVALID_RESPONSE",
            "Gemini did not return a non-empty refined_prompt.",
        )

    def string_list(name: str) -> list[str]:
        value = payload.get(name, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            return []
        return [item.strip() for item in value if item.strip()]

    return RefinedPrompt(
        refined_prompt=refined.strip(),
        improvements=string_list("improvements"),
        suggestions=string_list("suggestions"),
        model=model,
    )


def _generate(prompt: str, instructions: str | None, settings: Any) -> str:
    try:
        from google import genai
        from google.genai import errors as genai_errors
        from google.genai import types as genai_types
    except ImportError as exc:  # pragma: no cover - exercised only without the optional extra
        raise PromptRefineError(
            503,
            "GEMINI_UNAVAILABLE",
            "Prompt refinement needs the `google-genai` package (pip install google-genai).",
        ) from exc

    timeout_ms = max(1, int(settings.gemini_refine_timeout_seconds * 1000))
    client = genai.Client(
        api_key=settings.gemini_api_key,
        http_options=genai_types.HttpOptions(timeout=timeout_ms),
    )
    try:
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=build_user_prompt(prompt, instructions),
            config=genai_types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.3,
                response_mime_type="application/json",
            ),
        )
    except genai_errors.APIError as exc:
        try:
            status = int(getattr(exc, "code", 0) or 0)
        except (TypeError, ValueError):
            status = 0
        status_name = str(getattr(exc, "status", "") or "").upper()
        message = str(getattr(exc, "message", "") or exc)
        if status in (408, 504) or status_name in {"DEADLINE_EXCEEDED", "TIMEOUT"} or "deadline" in message.lower():
            raise PromptRefineError(
                504,
                "GEMINI_TIMEOUT",
                "Gemini did not answer before the configured timeout; increase VLM_GEMINI_REFINE_TIMEOUT_SECONDS.",
                {"provider_status": status or status_name or None},
            ) from exc
        if status == 429:
            raise PromptRefineError(
                429,
                "GEMINI_RATE_LIMITED",
                "Gemini quota is exhausted; try again later or check the API plan.",
                {"provider_status": status},
            ) from exc
        raise PromptRefineError(
            502 if status >= 500 or status == 0 else 422,
            "GEMINI_REQUEST_FAILED",
            f"Gemini could not refine the prompt: {message[:500]}",
            {"provider_status": status or status_name or None},
        ) from exc
    except Exception as exc:  # timeout/network/transport, keep the API stable
        name = type(exc).__name__
        text = str(exc).lower()
        if "timeout" in name.lower() or "timeout" in text or "deadline" in text:
            raise PromptRefineError(
                504,
                "GEMINI_TIMEOUT",
                "Gemini did not answer before the configured timeout.",
            ) from exc
        raise PromptRefineError(
            502,
            "GEMINI_UNAVAILABLE",
            f"Gemini request failed: {name}: {str(exc)[:300]}",
        ) from exc

    text = getattr(response, "text", None)
    if not isinstance(text, str) or not text.strip():
        raise PromptRefineError(
            502,
            "GEMINI_EMPTY_RESPONSE",
            "Gemini returned an empty refinement.",
        )
    return text


def refine_prompt(
    prompt: str,
    instructions: str | None,
    settings: Any,
) -> RefinedPrompt:
    if not settings.gemini_api_key:
        raise PromptRefineError(
            503,
            "GEMINI_NOT_CONFIGURED",
            "Prompt refinement is not configured: set GEMINI_API_KEY in the environment or .env.",
        )
    return parse_refinement(_generate(prompt, instructions, settings), model=settings.gemini_model)
