"""Prompt refinement: parsing, configuration errors and the HTTP contract."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from app.config import Settings
from app.services.prompt_refinement import (
    SYSTEM_PROMPT,
    PromptRefineError,
    RefinedPrompt,
    build_user_prompt,
    parse_refinement,
    refine_prompt,
)


def test_system_prompt_requires_semantic_fidelity_and_suggests_only_enrichments() -> None:
    lowered = SYSTEM_PROMPT.casefold()
    assert "semantic fidelity" in lowered
    assert "never add" in lowered
    assert "suggestions" in lowered
    assert "do not turn" in lowered
    prompt = build_user_prompt("Una persona apre una porta", "non inventare dettagli")
    assert "Una persona apre una porta" in prompt
    assert "refined_prompt must contain no detail" in prompt


def test_parse_refinement_accepts_fenced_json_and_lists() -> None:
    text = """```json
    {
      "refined_prompt": "A person opens the door with their right hand.",
      "improvements": ["one visible action", "added the hand/object relation"],
      "suggestions": ["Try the left hand if that is the target."]
    }
    ```"""
    result = parse_refinement(text, model="test-model")
    assert result.refined_prompt == "A person opens the door with their right hand."
    assert result.improvements == ["one visible action", "added the hand/object relation"]
    assert result.suggestions == ["Try the left hand if that is the target."]
    assert result.model == "test-model"


def test_parse_refinement_rejects_missing_prompt() -> None:
    with pytest.raises(PromptRefineError) as error:
        parse_refinement('{"improvements": ["x"]}')
    assert error.value.code == "GEMINI_INVALID_RESPONSE"
    assert error.value.status_code == 502


def test_refine_without_api_key_is_a_clear_503() -> None:
    settings = SimpleNamespace(
        gemini_api_key=None,
        gemini_model="test-model",
        gemini_refine_timeout_seconds=5.0,
    )
    with pytest.raises(PromptRefineError) as error:
        refine_prompt("a person opens a door", None, settings)
    assert error.value.status_code == 503
    assert error.value.code == "GEMINI_NOT_CONFIGURED"
    assert "administrator" in error.value.message
    assert "GEMINI_API_KEY" not in error.value.message


def test_refine_falls_back_when_primary_model_is_high_demand(monkeypatch) -> None:
    """A 503 demand spike on the primary model must not break Improve Prompt."""
    from app.services import prompt_refinement as refinement

    seen: list[str] = []

    def fake_generate(prompt: str, instructions: str | None, settings: object, *, model: str) -> str:
        seen.append(model)
        if model == "primary-model":
            raise PromptRefineError(
                502,
                "GEMINI_REQUEST_FAILED",
                "This model is currently experiencing high demand.",
                {"provider_status": 503},
            )
        return '{"refined_prompt": "A person opens a door.", "improvements": ["kept event"], "suggestions": []}'

    monkeypatch.setattr(refinement, "_generate", fake_generate)
    settings = SimpleNamespace(
        gemini_api_key="test-key",
        gemini_model="primary-model",
        gemini_fallback_models="fallback-one, fallback-two",
        gemini_refine_timeout_seconds=5.0,
    )
    result = refinement.refine_prompt("person opens door", None, settings)
    assert result.refined_prompt == "A person opens a door."
    assert result.model == "fallback-one"
    assert seen == ["primary-model", "fallback-one"]


def test_refine_does_not_fall_back_on_invalid_json(monkeypatch) -> None:
    from app.services import prompt_refinement as refinement

    seen: list[str] = []

    def fake_generate(prompt: str, instructions: str | None, settings: object, *, model: str) -> str:
        seen.append(model)
        return "not json"

    monkeypatch.setattr(refinement, "_generate", fake_generate)
    settings = SimpleNamespace(
        gemini_api_key="test-key",
        gemini_model="primary-model",
        gemini_fallback_models="fallback-one",
        gemini_refine_timeout_seconds=5.0,
    )
    with pytest.raises(PromptRefineError) as error:
        refinement.refine_prompt("person opens door", None, settings)
    assert error.value.code == "GEMINI_INVALID_RESPONSE"
    assert seen == ["primary-model"]


def test_refine_endpoint_returns_the_contract(client, monkeypatch) -> None:
    from app.api import prompts as prompts_api

    seen: dict[str, object] = {}

    def fake_refine(prompt: str, instructions: str | None, settings: object) -> RefinedPrompt:
        seen.update({"prompt": prompt, "instructions": instructions})
        return RefinedPrompt(
            refined_prompt="A person opens a door with their right hand.",
            improvements=["one atomic visible action"],
            suggestions=["Name the hand explicitly if it matters."],
            model="fake-model",
        )

    monkeypatch.setattr(prompts_api, "refine_prompt", fake_refine)
    response = client.post(
        "/api/v1/prompts/refine",
        json={"prompt": "person opens door", "instructions": "make it visual"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refined_prompt"].startswith("A person opens a door")
    assert body["improvements"] == ["one atomic visible action"]
    assert body["suggestions"]
    assert body["model"] == "fake-model"
    assert seen == {"prompt": "person opens door", "instructions": "make it visual"}


def test_refine_endpoint_maps_provider_errors(client, monkeypatch) -> None:
    from app.api import prompts as prompts_api

    def timeout(*_args, **_kwargs):
        raise PromptRefineError(504, "GEMINI_TIMEOUT", "Gemini did not answer in time.")

    monkeypatch.setattr(prompts_api, "refine_prompt", timeout)
    response = client.post("/api/v1/prompts/refine", json={"prompt": "person opens door"})
    assert response.status_code == 504
    assert response.json()["code"] == "GEMINI_TIMEOUT"


def test_refine_endpoint_validates_short_prompt(client) -> None:
    response = client.post("/api/v1/prompts/refine", json={"prompt": "x"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_refine_endpoint_default_click_sends_no_custom_instruction(client, monkeypatch) -> None:
    """The one-click Improve prompt action uses the built-in system rewrite."""
    from app.api import prompts as prompts_api

    seen: list[tuple[str, str | None]] = []

    def fake_refine(prompt: str, instructions: str | None, settings: object) -> RefinedPrompt:
        seen.append((prompt, instructions))
        return RefinedPrompt(
            refined_prompt="A person opens a door.",
            improvements=["kept the visible event"],
            suggestions=[],
            model="fake-model",
        )

    monkeypatch.setattr(prompts_api, "refine_prompt", fake_refine)
    for body in (
        {"prompt": "person opens door"},
        {"prompt": "person opens door", "instructions": "   "},
    ):
        response = client.post("/api/v1/prompts/refine", json=body)
        assert response.status_code == 200, response.text
        assert response.json()["refined_prompt"] == "A person opens a door."
    assert seen == [("person opens door", None), ("person opens door", None)]


def test_refine_endpoint_keeps_a_distinct_custom_instruction(client, monkeypatch) -> None:
    from app.api import prompts as prompts_api

    seen: list[str | None] = []

    def fake_refine(prompt: str, instructions: str | None, settings: object) -> RefinedPrompt:
        seen.append(instructions)
        return RefinedPrompt(refined_prompt=prompt, improvements=[], suggestions=[], model="m")

    monkeypatch.setattr(prompts_api, "refine_prompt", fake_refine)
    response = client.post(
        "/api/v1/prompts/refine",
        json={"prompt": "person opens door", "instructions": "  stay concise  "},
    )
    assert response.status_code == 200
    assert seen == ["stay concise"]


_TRANSIENT_GEMINI_ERRORS = {
    "GEMINI_TIMEOUT",
    "GEMINI_RATE_LIMITED",
    "GEMINI_UNAVAILABLE",
    "GEMINI_REQUEST_FAILED",
}

# Live checks are deliberately opt-in even when a key is present in `.env`:
# routine CI/fast test runs must not spend Gemini quota.  Set
# VLM_RUN_LIVE_GEMINI=1 for one explicit live sanity ping.
_LIVE_ENABLED = os.environ.get("VLM_RUN_LIVE_GEMINI") == "1"


def _live_refine(prompt: str, instructions: str | None):
    """Live calls are useful locally but must not fail CI on provider demand spikes."""
    try:
        return refine_prompt(prompt, instructions, Settings())
    except PromptRefineError as exc:
        if exc.code in _TRANSIENT_GEMINI_ERRORS:
            pytest.skip(f"Gemini live service unavailable ({exc.code})")
        raise


@pytest.mark.skipif(
    not (_LIVE_ENABLED and Settings().gemini_api_key),
    reason="live Gemini refinement needs GEMINI_API_KEY and VLM_RUN_LIVE_GEMINI=1",
)
def test_live_gemini_refinement_contract() -> None:
    """One-click default path: no custom instruction is sent."""
    result = _live_refine("a person opens a door", None)
    assert isinstance(result.refined_prompt, str) and len(result.refined_prompt) >= 3
    assert isinstance(result.improvements, list)
    assert isinstance(result.suggestions, list)


@pytest.mark.skipif(
    not (_LIVE_ENABLED and Settings().gemini_api_key),
    reason="live Gemini refinement needs GEMINI_API_KEY and VLM_RUN_LIVE_GEMINI=1",
)
@pytest.mark.parametrize(
    ("prompt", "language_markers"),
    [
        ("A person opens a door.", ("person", "door")),
        ("Una persona abre una puerta.", ("persona", "puerta")),
        ("Una persona apre una porta.", ("persona", "porta")),
    ],
)
def test_live_refinement_is_faithful_and_keeps_language(
    prompt: str, language_markers: tuple[str, ...]
) -> None:
    result = _live_refine(prompt, "Do not invent details.")
    refined = result.refined_prompt.casefold()
    assert any(marker in refined for marker in language_markers), result.refined_prompt
    invented = {
        "pomo",
        "maniglia",
        "knob",
        "handle",
        "fully open",
        "entirely",
        "completely open",
        "completamente",
    }
    assert not any(term in refined for term in invented), result.refined_prompt
